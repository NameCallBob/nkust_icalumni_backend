from django.contrib import admin

from apps.record.models import ContactMessage, AuthLog


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    """聯絡我們訊息（供管理員後台檢視/標記處理）"""
    list_display = ('name', 'email', 'phone', 'is_handled', 'created_at')
    list_filter = ('is_handled', 'created_at')
    search_fields = ('name', 'email', 'message')
    list_editable = ('is_handled',)
    readonly_fields = ('name', 'email', 'phone', 'message', 'created_at')
    ordering = ('-created_at',)


@admin.register(AuthLog)
class AuthLogAdmin(admin.ModelAdmin):
    """認證/帳號安全事件日誌（唯讀）"""
    list_display = ('timestamp', 'event', 'email_attempted', 'user', 'ip_address')
    list_filter = ('event', 'timestamp')
    search_fields = ('email_attempted', 'ip_address')
    readonly_fields = ('event', 'user', 'email_attempted', 'ip_address', 'user_agent', 'timestamp', 'detail')
    ordering = ('-timestamp',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
