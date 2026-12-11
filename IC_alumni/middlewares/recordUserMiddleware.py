# monitoring/middleware.py
import time
import json
import hashlib
import user_agents
import threading
from concurrent.futures import ThreadPoolExecutor
from django.utils.deprecation import MiddlewareMixin
from django.utils import timezone
from apps.record.models import RequestLog, IPLimit, ErrorLog, PerformanceMetric, QueryLog
from utils.get_ip import get_country_from_ip, get_client_ip
import traceback
import uuid
import logging
from urllib.parse import parse_qs

logger = logging.getLogger('nkust_ic_alumni')
monitor_logger = logging.getLogger('monitoring')

# 請求內容擷取上限（bytes）與序列化後寫入上限
MAX_BODY_CAPTURE = 64 * 1024
MAX_BODY_STORE = 10 * 1024
# 認證 / 註冊類路徑（429 時需寫入 auth 稽核）
AUTH_RATE_PATHS = ('login', 'forgot', 'register')

# Module-level thread pool for async logging (max 4 background workers)
_log_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='monitoring_log')


def _write_request_log(log_data):
    """Write request log in background thread."""
    from django.db import close_old_connections
    try:
        log = RequestLog.objects.create(**log_data)
        return log
    except Exception:
        monitor_logger.exception('寫入 RequestLog 失敗: %s %s', log_data.get('method'), log_data.get('path'))
    finally:
        close_old_connections()


def _write_request_log_with_error(log_data, error_data):
    """先寫 RequestLog，再於同一 worker 寫 ErrorLog 並連結（確保 FK 目標已存在）。"""
    from django.db import close_old_connections
    log = _write_request_log(log_data)
    try:
        ErrorLog.objects.create(request_log=log, **error_data)
    except Exception:
        monitor_logger.exception('寫入 ErrorLog 失敗')
    finally:
        close_old_connections()


def _write_error_only(error_data):
    """僅寫入 ErrorLog（無對應 RequestLog）。"""
    from django.db import close_old_connections
    try:
        ErrorLog.objects.create(**error_data)
    except Exception:
        monitor_logger.exception('寫入 ErrorLog 失敗')
    finally:
        close_old_connections()


def _log_auth_rate_limited(request, path):
    """429 發生於登入/忘記密碼/註冊路徑時，寫入認證稽核（log_auth_event 由 apps.record.func 提供）。"""
    try:
        from apps.record.func import log_auth_event
        log_auth_event(request, 'rate_limited', path=path)
    except Exception:
        monitor_logger.exception('log_auth_event 呼叫失敗: %s', path)


def _increment_ip_count(hashed_ip):
    """[效能修補] 於背景非阻塞地累加 IP 請求計數，不卡住請求主流程。"""
    from django.db import close_old_connections
    from django.db.models import F
    try:
        updated = IPLimit.objects.filter(hashed_ip=hashed_ip).update(
            request_count=F('request_count') + 1,
            total_request_count=F('total_request_count') + 1,
            last_request=timezone.now(),
        )
        if not updated:
            IPLimit.objects.get_or_create(
                hashed_ip=hashed_ip,
                defaults={'request_count': 1, 'total_request_count': 1},
            )
    except Exception:
        monitor_logger.exception('累加 IP 請求計數失敗')
    finally:
        close_old_connections()


def _write_performance_metric(metric_data):
    """Write performance metric in background thread."""
    from django.db import close_old_connections
    try:
        PerformanceMetric.objects.create(**metric_data)
    except Exception:
        monitor_logger.exception('寫入 PerformanceMetric 失敗')
    finally:
        close_old_connections()


def _write_query_log(query_log_data, query):
    """Write query log and update popular query in background thread."""
    from django.db import close_old_connections
    from apps.record.models import PopularQuery
    try:
        QueryLog.objects.create(**query_log_data)
        popular_query, created = PopularQuery.objects.get_or_create(query=query)
        popular_query.increment_search()
    except Exception:
        monitor_logger.exception('寫入 QueryLog/PopularQuery 失敗')
    finally:
        close_old_connections()


class MonitoringMiddleware(MiddlewareMixin):
    """整合監控中間件 - 使用背景執行緒處理日誌寫入以降低延遲"""

    def process_request(self, request):
        # 儲存請求開始時間
        request.start_time = time.time()
        # 預先產生請求 ID，供 RequestLog / ErrorLog / 稽核事件關聯
        request._log_id = uuid.uuid4().hex
        request.request_id = request._log_id
        # 擷取請求內容（僅 JSON/表單、限制大小；multipart 不讀取以免整包載入記憶體）
        request._log_body = None
        try:
            if request.method in ('POST', 'PUT', 'PATCH'):
                ctype = (request.META.get('CONTENT_TYPE') or '').split(';')[0].strip().lower()
                length = int(request.META.get('CONTENT_LENGTH') or 0)
                if ctype in ('application/json', 'application/x-www-form-urlencoded'):
                    if length <= MAX_BODY_CAPTURE:
                        request._log_body = (ctype, request.body)
                    else:
                        request._log_body = (ctype, None, length)
        except Exception:
            monitor_logger.exception('擷取請求內容失敗')

        # 檢查IP限制（必須阻擋被封鎖的IP）
        client_ip = self.get_client_ip(request)
        hashed_ip = IPLimit.hash_ip(client_ip)

        # [效能修補] 封鎖狀態快取 60 秒，避免每個請求都對 DB 做一次同步查詢。
        # 管理員手動封鎖最遲 60 秒內生效。
        from django.core.cache import cache
        block_key = f'ip_blocked:{hashed_ip}'
        is_blocked = cache.get(block_key)
        if is_blocked is None:
            try:
                ip_limit = IPLimit.objects.get(hashed_ip=hashed_ip)
                if ip_limit.is_blocked and ip_limit.block_until and ip_limit.block_until < timezone.now():
                    # 封鎖到期，解除
                    ip_limit.is_blocked = False
                    ip_limit.save(update_fields=['is_blocked'])
                    is_blocked = False
                else:
                    is_blocked = bool(ip_limit.is_blocked)
            except IPLimit.DoesNotExist:
                is_blocked = False
            except Exception:
                monitor_logger.exception('查詢 IPLimit 失敗')
                is_blocked = False
            try:
                cache.set(block_key, is_blocked, 60)
            except Exception:
                monitor_logger.exception('寫入封鎖狀態快取失敗')

        if is_blocked:
            from django.http import JsonResponse
            from utils.errors import build_error
            return JsonResponse(build_error('IP_BLOCKED', '您的 IP 暫時被限制訪問，請稍後再試'), status=403, json_dumps_params={'ensure_ascii': False})

        # [效能修補] 請求計數改為背景非阻塞更新，移出請求關鍵路徑
        try:
            _log_executor.submit(_increment_ip_count, hashed_ip)
        except Exception:
            monitor_logger.exception('提交 IP 計數任務失敗')

        return None

    def process_response(self, request, response):
        if not hasattr(request, 'start_time'):
            return response

        # 計算處理時間（毫秒）
        processing_time = (time.time() - request.start_time) * 1000

        # 排除靜態文件和監控自身的API請求
        path = request.path
        if self._is_excluded(request):
            return response

        # 獲取使用者ID（若已認證）
        user_id = None
        if hasattr(request, 'user') and request.user.is_authenticated:
            user_id = str(request.user.id)

        # 解析用戶代理
        user_agent_string = request.META.get('HTTP_USER_AGENT', '')
        user_agent_raw = user_agent_string
        device_type = "unknown"
        if user_agent_string:
            ua = user_agents.parse(user_agent_string)
            if ua.is_mobile:
                device_type = "mobile"
            elif ua.is_tablet:
                device_type = "tablet"
            elif ua.is_pc:
                device_type = "desktop"

        # 獲取IP和國家
        ip_address = self.get_client_ip(request)
        country = get_country_from_ip(ip_address)

        # 判斷是否為API調用
        is_api_call = path.startswith('/api/')

        # 獲取會話ID
        session_id = request.session.session_key if hasattr(request, 'session') else None

        # 獲取請求內容（由 process_request 擷取，這裡解析並遮罩）
        request_body = None
        if request.method in ['POST', 'PUT', 'PATCH']:
            request_body = self._parse_logged_body(getattr(request, '_log_body', None))

        # 401/403 且無使用者：記錄請求是否帶有認證 cookie，便於區分未登入與 token 失效
        had_auth_cookie = None
        if response.status_code in (401, 403) and not user_id:
            had_auth_cookie = any(
                any(m in name.lower() for m in ('access', 'token', 'jwt', 'session'))
                for name in request.COOKIES
            )

        # 獲取響應大小
        # [效能修補] 優先使用 Content-Length 標頭，避免存取 response.content 觸發整體渲染/破壞串流
        response_size = 0
        content_length = response.get('Content-Length') if hasattr(response, 'get') else None
        if content_length is not None:
            try:
                response_size = int(content_length)
            except (TypeError, ValueError):
                response_size = 0
        elif hasattr(response, 'content') and not getattr(response, 'streaming', False):
            response_size = len(response.content)

        # 準備日誌資料（在主執行緒收集，傳給背景執行緒寫入）
        body_json = None
        if request_body:
            body_json = json.dumps(request_body, ensure_ascii=False, default=str)
            if len(body_json) > MAX_BODY_STORE:
                body_json = json.dumps({'_truncated': body_json[:MAX_BODY_STORE]}, ensure_ascii=False)
        if had_auth_cookie is not None:
            note = {'had_auth_cookie': had_auth_cookie}
            if body_json is None:
                body_json = json.dumps(note)
            else:
                body_json = body_json[:MAX_BODY_STORE] + ' ' + json.dumps(note)

        log_data = {
            'id': getattr(request, '_log_id', None) or uuid.uuid4().hex,
            'user_id': user_id,
            'ip_address': ip_address,
            'method': request.method,
            'path': path[:255],
            # [資安修補 SEC-011] query string 同樣可能帶 token/code 等敏感值，寫入前一併遮罩。
            'query_params': json.dumps(self._redact_sensitive(dict(request.GET))) if request.GET else None,
            'request_body': body_json,
            'response_status': response.status_code,
            'response_size': response_size,
            'processing_time': processing_time,
            'user_agent': user_agent_raw[:2000] if user_agent_raw else user_agent_raw,
            'referer': self._strip_referer(request.META.get('HTTP_REFERER')),
            'device_type': device_type,
            'country': country,
            'is_api_call': is_api_call,
            'user_session': session_id,
        }

        # 異步寫入 RequestLog（若本請求有例外，ErrorLog 於同一 worker 內接續寫入並連結）
        pending_error = getattr(request, '_pending_error', None)
        try:
            if pending_error:
                _log_executor.submit(_write_request_log_with_error, log_data, pending_error)
            else:
                _log_executor.submit(_write_request_log, log_data)
        except Exception:
            monitor_logger.exception('提交 RequestLog 任務失敗')

        # 登入/忘記密碼/註冊被限流（429）時寫入認證稽核
        if response.status_code == 429 and any(k in path.lower() for k in AUTH_RATE_PATHS):
            _log_auth_rate_limited(request, path)

        # 異步寫入 PerformanceMetric（僅在超過1秒時）
        if processing_time > 1000:
            metric_data = {
                'metric_type': "api_response",
                'name': f"{request.method} {path}",
                'value': processing_time,
                'unit': "ms",
                'details': {
                    'endpoint': path,
                    'method': request.method,
                    'params': dict(request.GET),
                },
            }
            _log_executor.submit(_write_performance_metric, metric_data)

        # 異步寫入 QueryLog 和更新 PopularQuery
        if 'search' in request.GET or 'query' in request.GET or 'q' in request.GET:
            query = request.GET.get('search') or request.GET.get('query') or request.GET.get('q')
            if query:
                hashed_ip = QueryLog.hash_ip(ip_address)
                query_log_data = {
                    'query': query,
                    'search_type': self.determine_search_type(path),
                    'hashed_ip': hashed_ip,
                    'device_type': device_type,
                    'country': country,
                    'request_log': None,
                    'results_count': self.get_response_result_count(response),
                    'processing_time': processing_time,
                }
                _log_executor.submit(_write_query_log, query_log_data, query)

        return response

    def process_exception(self, request, exception):
        """處理請求異常（背景寫入）"""
        tb = traceback.format_exc()
        exc_str = str(exception)
        try:
            uid = request.user.id if hasattr(request, 'user') and request.user.is_authenticated else None
        except Exception:
            uid = None
        prefix = f"{request.method} {request.path} user={uid}"
        error_data = {
            'level': "error",
            'message': f"{prefix} {exc_str}",
            'traceback': tb,
        }
        try:
            if self._is_excluded(request) or not hasattr(request, 'start_time'):
                _log_executor.submit(_write_error_only, error_data)
            else:
                # 交由 process_response 於 RequestLog 寫入後連結 ErrorLog
                request._pending_error = error_data
        except Exception:
            monitor_logger.exception('處理例外記錄失敗')
        return None

    @staticmethod
    def _is_excluded(request):
        """排除靜態檔、媒體檔與監控自身的 GET 查詢（寫入類操作仍需記錄）。"""
        path = request.path
        if path.startswith('/static/') or path.startswith('/media/'):
            return True
        return path.startswith('/api/monitoring/') and request.method == 'GET'

    @staticmethod
    def _strip_referer(referer):
        """移除 Referer 的 query string / fragment 並截斷長度。"""
        if not referer:
            return referer
        return referer.split('?', 1)[0].split('#', 1)[0][:2000]

    def _parse_logged_body(self, captured):
        """解析 process_request 擷取的內容；無法解析時只記錄長度，不存原始字串。"""
        if not captured:
            return None
        try:
            if len(captured) == 3:
                return f"<unparsed {captured[2]} bytes>"
            ctype, raw = captured
            if not raw:
                return None
            if ctype == 'application/json':
                try:
                    data = json.loads(raw.decode('utf-8'))
                except Exception:
                    return f"<unparsed {len(raw)} bytes>"
                if not isinstance(data, (dict, list)):
                    return f"<unparsed {len(raw)} bytes>"
            else:
                data = {k: (v if len(v) > 1 else v[0])
                        for k, v in parse_qs(raw.decode('utf-8'), keep_blank_values=True).items()}
            return self._redact_sensitive(data)
        except Exception:
            monitor_logger.exception('解析請求內容失敗')
            return "<unparsed body>"

    # [資安修補 HIGH-5] 敏感欄位遮罩名單
    SENSITIVE_KEYS = {
        'password', 'new_password', 'old_password', 'confirm_password',
        'code', 'token', 'access', 'refresh', 'secret', 'authorization',
    }
    # 子字串比對：鍵名含下列片段即遮罩
    SENSITIVE_SUBSTRINGS = (
        'pass', 'pwd', 'token', 'secret', 'otp', 'code', 'auth', 'key',
        'cookie', 'session', 'refresh', 'access',
    )

    def _is_sensitive_key(self, k):
        if not isinstance(k, str):
            return False
        lk = k.lower()
        return lk in self.SENSITIVE_KEYS or any(sub in lk for sub in self.SENSITIVE_SUBSTRINGS)

    def _redact_sensitive(self, body):
        """遞迴遮罩請求內容中的敏感欄位，避免明文寫入日誌資料庫。"""
        try:
            if isinstance(body, dict):
                redacted = {}
                for k, v in body.items():
                    if self._is_sensitive_key(k):
                        redacted[k] = '***REDACTED***'
                    else:
                        redacted[k] = self._redact_sensitive(v)
                return redacted
            if isinstance(body, list):
                return [self._redact_sensitive(v) for v in body]
            if isinstance(body, str):
                return body[:500]
        except Exception:
            monitor_logger.exception('遮罩敏感欄位失敗')
            return '<redaction failed>'
        return body

    def get_client_ip(self, request):
        """獲取客戶端真實 IP 地址（邏輯統一移至 utils.get_ip.get_client_ip，避免多處實作漂移）。"""
        return get_client_ip(request)

    def determine_search_type(self, path):
        """根據路徑確定搜索類型"""
        if '/products/' in path:
            return 'product_search'
        elif '/articles/' in path:
            return 'article_search'
        elif '/users/' in path:
            return 'user_search'
        else:
            return 'general_search'

    def get_response_result_count(self, response):
        """嘗試從響應中獲取結果計數"""
        if hasattr(response, 'data') and isinstance(response.data, dict):
            if 'count' in response.data:
                return response.data['count']
            elif 'results' in response.data and isinstance(response.data['results'], list):
                return len(response.data['results'])
        return 0
