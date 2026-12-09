"""統一錯誤回應格式（全部使用繁體中文）。

所有 API 錯誤皆回傳：

    {
        "success": false,
        "code": "NOT_FOUND",          # 機器可讀的錯誤代碼（英文大寫）
        "message": "找不到指定的資料",   # 給使用者看的中文訊息
        "detail": "找不到指定的資料",    # 與 message 相同，向下相容舊前端 / DRF 慣例
        "errors": {"email": ["…"]}     # 選填：欄位級錯誤（驗證失敗時）
    }

用法：
    from utils.errors import error_response
    return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
"""
from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

# HTTP 狀態碼 → (錯誤代碼, 預設中文訊息)
DEFAULT_ERRORS = {
    400: ('BAD_REQUEST', '請求內容有誤'),
    401: ('UNAUTHENTICATED', '請先登入'),
    403: ('PERMISSION_DENIED', '您沒有權限執行此操作'),
    404: ('NOT_FOUND', '找不到指定的資料'),
    405: ('METHOD_NOT_ALLOWED', '不支援此請求方法'),
    406: ('NOT_ACCEPTABLE', '不支援要求的回應格式'),
    409: ('CONFLICT', '資料衝突，請重新整理後再試'),
    413: ('PAYLOAD_TOO_LARGE', '上傳內容過大'),
    415: ('UNSUPPORTED_MEDIA_TYPE', '不支援的資料格式'),
    429: ('THROTTLED', '請求過於頻繁，請稍後再試'),
    500: ('SERVER_ERROR', '伺服器發生錯誤，請稍後再試'),
}

# DRF 內建英文訊息 → 中文（以 exception.default_code 對應）
_CODE_MESSAGES = {
    'not_authenticated': '請先登入',
    'authentication_failed': '登入驗證失敗，請重新登入',
    'permission_denied': '您沒有權限執行此操作',
    'not_found': '找不到指定的資料',
    'method_not_allowed': '不支援此請求方法',
    'not_acceptable': '不支援要求的回應格式',
    'unsupported_media_type': '不支援的資料格式',
    'parse_error': '請求格式錯誤，無法解析',
    'throttled': '請求過於頻繁，請稍後再試',
    'token_not_valid': '登入已過期，請重新登入',
    'invalid': '輸入資料不正確',
    'required': '此欄位為必填',
    'null': '此欄位不可為空值',
    'blank': '此欄位不可為空白',
    'max_length': '輸入內容過長',
    'min_length': '輸入內容過短',
    'unique': '此值已存在',
    'does_not_exist': '指定的資料不存在',
}


def _flatten(value):
    """把 DRF 的巢狀錯誤結構轉為純 Python（list/dict/str）。"""
    if isinstance(value, dict):
        return {str(k): _flatten(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_flatten(v) for v in value]
    return str(value)


def _first_message(errors):
    """取出第一則可讀訊息，當作整體 message。"""
    if isinstance(errors, dict):
        for v in errors.values():
            m = _first_message(v)
            if m:
                return m
    elif isinstance(errors, list):
        for v in errors:
            m = _first_message(v)
            if m:
                return m
    elif errors:
        return str(errors)
    return ''


def build_error(code, message, errors=None):
    body = {'success': False, 'code': code, 'message': message, 'detail': message}
    if errors:
        body['errors'] = errors
    return body


def error_response(code, message, http_status=400, errors=None, headers=None):
    """建立統一格式的錯誤 Response。"""
    return Response(build_error(code, message, errors), status=http_status, headers=headers)


def validation_error_response(serializer_errors, message='輸入資料驗證失敗，請檢查欄位'):
    """serializer.errors → 統一格式 400。"""
    return error_response('VALIDATION_ERROR', message, status.HTTP_400_BAD_REQUEST,
                          errors=_flatten(serializer_errors))


def custom_exception_handler(exc, context):
    """DRF EXCEPTION_HANDLER：把所有例外轉成統一中文格式。"""
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(exc.messages)
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None:
        return None  # 未預期例外交給 Django 的 500 處理

    http_status = response.status_code
    default_code, default_msg = DEFAULT_ERRORS.get(http_status, ('ERROR', '發生錯誤，請稍後再試'))

    if isinstance(exc, exceptions.ValidationError):
        errors = _flatten(exc.detail)
        if isinstance(errors, list):
            errors = {'non_field_errors': errors}
        response.data = build_error('VALIDATION_ERROR', '輸入資料驗證失敗，請檢查欄位', errors)
        return response

    code = getattr(exc, 'default_code', None) or ''
    message = _CODE_MESSAGES.get(code)
    if isinstance(exc, exceptions.Throttled) and exc.wait:
        message = f'請求過於頻繁，請於 {int(exc.wait)} 秒後再試'
    if message is None:
        # 自訂例外若帶了中文訊息就保留，否則用狀態碼預設
        raw = str(getattr(exc, 'detail', '') or '')
        message = raw if any('一' <= ch <= '鿿' for ch in raw) else default_msg
    response.data = build_error(default_code if http_status != 401 or code != 'token_not_valid'
                                else 'TOKEN_INVALID', message)
    return response
