"""監控與稽核（record app）。

這個 app 存的是**稽核軌跡**：誰在什麼時候改了什麼、來源 IP 是什麼。
它有兩個必須守住的性質：

1. **只有管理員看得到**——稽核記錄本身含有 IP、請求內容等敏感資料。
2. **記錄裡不得含有密碼**——CRUDLog 會對被監控模型做欄位快照，
   `Private` 也在監控清單裡，快照時若不遮罩就會把密碼雜湊寫進稽核表，
   等於在資料庫裡多存一份憑證副本。
"""
import json
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.record.models import (
    CRUDLog, ErrorLog, IPLimit, PopularQuery, QueryLog, RequestLog,
)
from tests import factories

pytestmark = pytest.mark.django_db

MONITORING_ENDPOINTS = [
    "/api/monitoring/requests/",
    "/api/monitoring/queries/",
    "/api/monitoring/popular-queries/",
    "/api/monitoring/ip-limits/",
    "/api/monitoring/crud-logs/",
    "/api/monitoring/errors/",
    "/api/monitoring/performance/",
]


# ══════════════════════════════════════════════════════════════════════
# 存取控制
# ══════════════════════════════════════════════════════════════════════
@pytest.mark.security
@pytest.mark.parametrize("url", MONITORING_ENDPOINTS)
def test_monitoring_is_closed_to_anonymous_and_members(anon_client, member_client, url):
    """稽核資料只有管理員能讀。"""
    assert anon_client.get(url).status_code in (401, 403), f"{url} 對匿名開放"
    assert member_client.get(url).status_code in (401, 403), f"{url} 對一般會員開放"


# 含 IP、請求內容的稽核端點只開放 superuser
SUPERUSER_ONLY_ENDPOINTS = [
    "/api/monitoring/requests/",
    "/api/monitoring/ip-limits/",
    "/api/monitoring/crud-logs/",
    "/api/monitoring/errors/",
]
STAFF_READABLE_ENDPOINTS = [u for u in MONITORING_ENDPOINTS if u not in SUPERUSER_ONLY_ENDPOINTS]


@pytest.mark.parametrize("url", STAFF_READABLE_ENDPOINTS)
def test_staff_can_read_monitoring_data(staff_client, url):
    assert staff_client.get(url).status_code == 200


@pytest.mark.security
@pytest.mark.parametrize("url", SUPERUSER_ONLY_ENDPOINTS)
def test_staff_non_superuser_cannot_read_sensitive_audit_data(staff_client, url):
    assert staff_client.get(url).status_code == 403, f"{url} 對非 superuser 的 staff 開放"


@pytest.mark.parametrize("url", SUPERUSER_ONLY_ENDPOINTS)
def test_superuser_can_read_sensitive_audit_data(super_client, url):
    assert super_client.get(url).status_code == 200


@pytest.mark.security
@pytest.mark.parametrize("url", MONITORING_ENDPOINTS)
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_monitoring_collections_reject_write_methods(super_client, url, method):
    """稽核記錄是唯讀的；寫入動詞一律 405，連 superuser 也不例外。"""
    assert getattr(super_client, method)(url, {}, format="json").status_code == 405


@pytest.mark.security
def test_error_log_detail_rejects_write_methods(super_client, db):
    log = ErrorLog.objects.create(level="error", message="boom")
    url = f"/api/monitoring/errors/{log.pk}/"
    assert super_client.get(url).status_code == 200
    for method in ("put", "patch", "delete"):
        assert getattr(super_client, method)(url, {}, format="json").status_code == 405
    assert ErrorLog.objects.filter(pk=log.pk).exists()


def test_error_log_can_be_marked_handled(super_client, super_user, db):
    log = ErrorLog.objects.create(level="error", message="boom")
    resp = super_client.post(f"/api/monitoring/errors/{log.pk}/mark_handled/")
    assert resp.status_code == 200
    log.refresh_from_db()
    assert log.handled and log.handled_by_id == super_user.pk


# ══════════════════════════════════════════════════════════════════════
# IP 封鎖管理
# ══════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("hours", ["abc", 0, -5, 8761, None])
def test_ip_block_rejects_invalid_hours(super_client, db, hours):
    ip = IPLimit.objects.create(hashed_ip="h" * 16)
    resp = super_client.post(
        f"/api/monitoring/ip-limits/{ip.pk}/block/", {"hours": hours}, format="json"
    )
    assert resp.status_code == 400
    ip.refresh_from_db()
    assert not ip.is_blocked


def test_ip_block_and_unblock_with_valid_hours(super_client, db, caplog):
    ip = IPLimit.objects.create(hashed_ip="h" * 16)
    with caplog.at_level("WARNING"):
        resp = super_client.post(
            f"/api/monitoring/ip-limits/{ip.pk}/block/", {"hours": 8760}, format="json"
        )
    assert resp.status_code == 200
    ip.refresh_from_db()
    assert ip.is_blocked and ip.block_until > timezone.now() + timedelta(hours=8759)
    assert any("actor=" in r.getMessage() for r in caplog.records)

    assert super_client.post(f"/api/monitoring/ip-limits/{ip.pk}/unblock/").status_code == 200
    ip.refresh_from_db()
    assert not ip.is_blocked


@pytest.mark.parametrize("query", ["days=abc", "limit=x"])
def test_statistics_params_reject_invalid_values(staff_client, query):
    assert staff_client.get(f"/api/monitoring/queries/popular_terms/?{query}").status_code == 400


def test_statistics_days_is_clamped(super_client, db):
    assert super_client.get("/api/monitoring/requests/statistics/?days=999999999").status_code == 200


def test_request_statistics_endpoint_works(super_client, db):
    assert super_client.get("/api/monitoring/requests/statistics/").status_code == 200


def test_popular_terms_endpoint_works(staff_client, db):
    QueryLog.objects.create(query="熱門關鍵字", hashed_ip="x" * 16)
    assert staff_client.get("/api/monitoring/queries/popular_terms/").status_code == 200


# ══════════════════════════════════════════════════════════════════════
# 查詢記錄
# ══════════════════════════════════════════════════════════════════════
def test_public_search_records_the_query(anon_client, db):
    """公開搜尋會留下查詢記錄，供站方分析熱門關鍵字。"""
    factories.MemberFactory(name="被搜尋的系友", is_show=True)

    anon_client.get("/member/any/alumni-search/", {"q": "被搜尋的系友"})

    assert QueryLog.objects.filter(query="被搜尋的系友").exists()
    assert PopularQuery.objects.filter(query="被搜尋的系友").exists()


@pytest.mark.security
def test_query_log_stores_a_hashed_ip_not_the_raw_one(anon_client, db):
    """查詢記錄只能存雜湊後的 IP。

    原始 IP 是個資。這張表會長期保留（`LOG_RETENTION_DAYS` 30 天）並被管理端
    列出，存明文等於把所有訪客的 IP 攤在後台。
    """
    factories.MemberFactory(name="哨兵", is_show=True)
    anon_client.get("/member/any/alumni-search/", {"q": "哨兵"}, REMOTE_ADDR="203.0.113.77")

    log = QueryLog.objects.filter(query="哨兵").first()
    assert log is not None
    assert log.hashed_ip != "203.0.113.77", "查詢記錄存了原始 IP"
    assert "203.0.113.77" not in (log.hashed_ip or "")


def test_repeated_searches_increment_the_popularity_counter(anon_client, db):
    factories.MemberFactory(name="重複搜尋", is_show=True)

    for _ in range(3):
        anon_client.get("/member/any/alumni-search/", {"q": "重複搜尋"})

    popular = PopularQuery.objects.get(query="重複搜尋")
    assert popular.frequency >= 3


# ══════════════════════════════════════════════════════════════════════
# CRUD 稽核記錄
# ══════════════════════════════════════════════════════════════════════
def test_creating_a_monitored_model_is_logged(crud_logging_enabled, django_capture_on_commit_callbacks, db):
    """被監控模型的建立會留下稽核記錄。

    預設情況下 `tests/conftest.py` 會把 CRUDLog 的背景寫入停用（避免污染查詢
    次數與製造跨執行緒的 DB 競爭）；這組測試用 `crud_logging_enabled` 夾具
    明確把它改成同步寫入後才驗證。
    """
    with django_capture_on_commit_callbacks(execute=True):
        member = factories.MemberFactory(name="會被記錄的會員")

    assert CRUDLog.objects.filter(
        model_name__iexact="member", action_type="create", object_id=str(member.id)
    ).exists()


def test_deleting_a_monitored_model_is_logged(crud_logging_enabled, django_capture_on_commit_callbacks, db):
    position = factories.PositionFactory(title="會被刪除的職位")
    position_id = position.id
    with django_capture_on_commit_callbacks(execute=True):
        position.delete()

    assert CRUDLog.objects.filter(
        model_name__iexact="position", action_type="delete", object_id=str(position_id)
    ).exists()


def test_updating_a_model_without_file_fields_is_logged(crud_logging_enabled, django_capture_on_commit_callbacks, db):
    position = factories.PositionFactory(title="改名前")
    position.title = "改名後"
    with django_capture_on_commit_callbacks(execute=True):
        position.save()

    assert CRUDLog.objects.filter(
        model_name__iexact="position", action_type="update", object_id=str(position.id)
    ).exists()


def test_updating_a_model_with_an_image_field_is_logged(crud_logging_enabled, django_capture_on_commit_callbacks, db):
    """含圖片欄位的模型被修改時，同樣必須留下稽核記錄。"""
    member = factories.MemberFactory(name="改名前")
    member.name = "改名後"
    with django_capture_on_commit_callbacks(execute=True):
        member.save()

    assert CRUDLog.objects.filter(
        model_name__iexact="member", action_type="update", object_id=str(member.id)
    ).exists(), "含 ImageField 的模型更新沒有留下稽核記錄"


@pytest.mark.security
def test_crud_log_never_stores_password_values(crud_logging_enabled, django_capture_on_commit_callbacks, db):
    """`Private` 在監控清單內，其快照必須遮罩密碼欄位。

    不遮罩的話，稽核表會累積每個帳號的密碼雜湊；稽核表通常備份保存更久、
    存取控制也比帳號主檔鬆，等於製造了第二個、更好偷的憑證來源。
    """
    user = factories.PrivateFactory(email="audited@example.invalid")
    user.is_active = False
    with django_capture_on_commit_callbacks(execute=True):
        user.save()

    snapshots = CRUDLog.objects.filter(model_name__iexact="private").values_list(
        "data_snapshot", flat=True
    )
    assert snapshots, "帳號變更沒有留下稽核記錄"

    for snapshot in snapshots:
        serialized = str(snapshot)
        assert "pbkdf2_" not in serialized
        assert user.password not in serialized, "稽核快照含有密碼雜湊"


# ══════════════════════════════════════════════════════════════════════
# 監控中介層（測試設定預設移除，這裡明確裝回來驗證）
# ══════════════════════════════════════════════════════════════════════
def test_monitoring_middleware_records_requests(settings, anon_client, db, monkeypatch):
    """裝上 MonitoringMiddleware 後，請求會被記錄下來。

    測試設定預設把這層中介層拿掉（它在背景執行緒寫 DB，會讓 in-memory SQLite
    產生隨機鎖競爭、也會污染查詢次數預算測試）。這條測試把它裝回來，並把
    背景 executor 換成同步執行，確保結果是確定性的。
    """
    from IC_alumni.middlewares import recordUserMiddleware as mw

    class _Sync:
        @staticmethod
        def submit(fn, *args, **kwargs):
            fn(*args, **kwargs)

    monkeypatch.setattr(mw, "_log_executor", _Sync)
    settings.MIDDLEWARE = list(settings.MIDDLEWARE) + [
        "IC_alumni.middlewares.recordUserMiddleware.MonitoringMiddleware"
    ]

    anon_client.get("/api/seo/robots.txt")

    assert RequestLog.objects.filter(path="/api/seo/robots.txt", method="GET").exists()


class _CapturingExecutor:
    """取代 _log_executor，攔截準備寫入的 log_data 而不真的寫 DB。"""

    def __init__(self):
        self.calls = []

    def submit(self, fn, *args, **kwargs):
        self.calls.append((fn.__name__, args))


def _captured_request_log(monkeypatch, request, response_status=200):
    from django.http import HttpResponse

    from IC_alumni.middlewares import recordUserMiddleware as mw

    executor = _CapturingExecutor()
    monkeypatch.setattr(mw, "_log_executor", executor)
    monkeypatch.setattr(mw, "get_country_from_ip", lambda ip: "TW")
    middleware = mw.MonitoringMiddleware(lambda r: HttpResponse(status=response_status))
    middleware.process_request(request)
    middleware.process_response(request, HttpResponse(status=response_status))
    return next(args[0] for name, args in executor.calls if name == "_write_request_log")


@pytest.mark.security
def test_middleware_redacts_password_in_json_body(monkeypatch):
    from django.test import RequestFactory

    request = RequestFactory().post(
        "/basic/login", data=json.dumps({"email": "a@example.invalid", "password": "S3cret-pw"}),
        content_type="application/json",
    )
    log_data = _captured_request_log(monkeypatch, request)
    assert "S3cret-pw" not in (log_data["request_body"] or "")
    assert "REDACTED" in log_data["request_body"]


@pytest.mark.security
def test_middleware_redacts_password1_in_form_body(monkeypatch):
    from django.test import RequestFactory

    request = RequestFactory().post("/basic/register", data={"email": "a@example.invalid", "password1": "S3cret-pw"})
    log_data = _captured_request_log(monkeypatch, request)
    assert "S3cret-pw" not in (log_data["request_body"] or "")


@pytest.mark.security
def test_middleware_never_stores_raw_unparsed_body(monkeypatch):
    """無法解析的內容只記長度，不得把原始字串（可能含密碼）寫進去。"""
    from django.test import RequestFactory

    request = RequestFactory().post(
        "/basic/login", data='{"password": "S3cret-pw"', content_type="application/json"
    )
    log_data = _captured_request_log(monkeypatch, request)
    assert "S3cret-pw" not in (log_data["request_body"] or "")


# ══════════════════════════════════════════════════════════════════════
# 保留期限清理
# ══════════════════════════════════════════════════════════════════════
def test_cleanup_old_logs_removes_only_expired_rows(db):
    from apps.record.func import cleanup_old_logs

    old = timezone.now() - timedelta(days=60)
    old_req = RequestLog.objects.create(ip_address="127.0.0.1", method="GET", path="/old", response_status=200, processing_time=1)
    new_req = RequestLog.objects.create(ip_address="127.0.0.1", method="GET", path="/new", response_status=200, processing_time=1)
    RequestLog.objects.filter(pk=old_req.pk).update(timestamp=old)
    handled = ErrorLog.objects.create(level="error", message="old handled", handled=True)
    unhandled = ErrorLog.objects.create(level="error", message="old unhandled")
    ErrorLog.objects.filter(pk__in=[handled.pk, unhandled.pk]).update(timestamp=old)

    result = cleanup_old_logs(days=30)

    assert not RequestLog.objects.filter(pk=old_req.pk).exists()
    assert RequestLog.objects.filter(pk=new_req.pk).exists()
    assert not ErrorLog.objects.filter(pk=handled.pk).exists()
    assert ErrorLog.objects.filter(pk=unhandled.pk).exists(), "未處理的錯誤不應被清掉"
    assert result["request_logs"] == 1 and result["error_logs"] == 1


# ══════════════════════════════════════════════════════════════════════
# 登入稽核（AuthLog）
# ══════════════════════════════════════════════════════════════════════
@pytest.fixture
def _auth_log_model(monkeypatch):
    """AuthLog 預設走背景執行緒；測試改為同步寫入。"""
    import apps.record.func as record_func
    from apps.record.models import AuthLog

    class _Immediate:
        @staticmethod
        def submit(fn, *args, **kwargs):
            fn(*args, **kwargs)

    monkeypatch.setattr(record_func, "_auth_log_executor", _Immediate)
    return AuthLog


def test_login_success_is_audited(anon_client, _auth_log_model, db):
    AuthLog = _auth_log_model
    user = factories.PrivateFactory(email="login-ok@example.invalid")
    resp = anon_client.post(
        "/basic/login", {"email": user.email, "password": factories.DEFAULT_TEST_PASSWORD}, format="json"
    )
    assert resp.status_code == 200
    assert AuthLog.objects.filter(event="login_success", user=user).count() == 1


def test_login_failure_is_audited_without_password(anon_client, _auth_log_model, db):
    AuthLog = _auth_log_model
    resp = anon_client.post(
        "/basic/login", {"email": "nobody@example.invalid", "password": "Wrong-pw-123"}, format="json"
    )
    assert resp.status_code in (400, 401)
    logs = list(AuthLog.objects.filter(event="login_failed").values())
    assert len(logs) == 1
    assert logs[0]["email_attempted"] == "nobody@example.invalid"
    assert "Wrong-pw-123" not in str(logs)
