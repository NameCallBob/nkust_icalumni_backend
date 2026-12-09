from drf_yasg.utils import swagger_auto_schema
from drf_yasg import openapi

from rest_framework import status, viewsets , permissions
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from apps.private.cookie_auth import CookieJWTAuthentication as JWTAuthentication  # [資安修補 SEC-015] alias 成 cookie-aware 版本，向下相容 header 認證
from apps.picture.models import SlideImage
from apps.picture.serializer import  SlideImageSerializer
from rest_framework.decorators import action
from rest_framework.decorators import permission_classes,authentication_classes
from IC_alumni.permission.staff import IsStaffPermission  # [資安修補 HIGH-3]
from django.core.cache import cache
from utils.errors import error_response, validation_error_response

# [效能修補 M2] 首頁輪播為高流量、低變動的公開資料，快取其結果
SLIDES_ACTIVE_CACHE_KEY = 'slides_active_v1'
SLIDES_ACTIVE_CACHE_TTL = 300  # 秒


def _invalidate_slides_cache():
    cache.delete(SLIDES_ACTIVE_CACHE_KEY)


# SlideImageViewSet
class SlideImageViewSet(viewsets.ViewSet):
    parser_classes = [MultiPartParser, FormParser, JSONParser]


    @swagger_auto_schema(
        operation_description="取得所有的圖片",
        responses={200: SlideImageSerializer(many=True), 400: '錯誤的請求'},
    )
    @action(methods=['get'],detail=False,
            authentication_classes=[JWTAuthentication],permission_classes=[permissions.IsAuthenticated])
    def all(self, request):  # 'list' 改名為 'all'
        queryset = SlideImage.objects.all().order_by('-priority', '-created_at')
        serializer = SlideImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="取得所有的圖片",
        responses={200: SlideImageSerializer(many=True), 400: '錯誤的請求'},
    )
    @action(methods=['get'],detail=False,
            authentication_classes=[],permission_classes=[permissions.AllowAny])
    def active(self, request):  # 'list' 改名為 'all'
        # [效能修補 M2] 先讀快取，未命中才查詢資料庫
        data = cache.get(SLIDES_ACTIVE_CACHE_KEY)
        if data is None:
            queryset = SlideImage.objects.filter(active=True).order_by('-priority', '-created_at')
            data = SlideImageSerializer(queryset, many=True).data
            cache.set(SLIDES_ACTIVE_CACHE_KEY, data, SLIDES_ACTIVE_CACHE_TTL)
        return Response(data)

    @swagger_auto_schema(
        operation_description="創建圖片",
        request_body=SlideImageSerializer,
        responses={
            201: openapi.Response('成功創建', SlideImageSerializer),
            400: '資料格式錯誤',
            403: '無權限創建',
        },
    )
    # [資安修補 HIGH-3] 首頁輪播管理僅限 staff
    @action(methods=['post'],detail=False,
            authentication_classes=[JWTAuthentication],permission_classes=[IsStaffPermission])
    def add(self, request):  # 'create' 改名為 'add'
        if not request.user.is_authenticated:
            return error_response('PERMISSION_DENIED', '您沒有權限新增此資料', status.HTTP_403_FORBIDDEN)

        serializer = SlideImageSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            _invalidate_slides_cache()  # [效能修補 M2]
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="根據 ID 取得圖片",
        responses={
            200: SlideImageSerializer,
            404: '找不到圖片',
        },
    )
    @action(methods=['get'],detail=False,
            authentication_classes=[],permission_classes=[permissions.AllowAny])
    def getOne_active(self, request):  # 'retrieve' 改名為 'get'
        try:
            pk = request.GET['id']
            slide_image = SlideImage.objects.get(pk=pk , active=True)
        except SlideImage.DoesNotExist:
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        except KeyError:
            return error_response('MISSING_PARAMETER', '缺少必要參數：id', status.HTTP_400_BAD_REQUEST)
        serializer = SlideImageSerializer(slide_image)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="根據 ID 取得圖片",
        responses={
            200: SlideImageSerializer,
            404: '找不到圖片',
        },
    )
    @action(methods=['get'],detail=False,
            authentication_classes=[JWTAuthentication],permission_classes=[permissions.IsAuthenticated])
    def getOne_auth(self, request):  # 'retrieve' 改名為 'get'
        try:
            pk = request.GET['id']
            slide_image = SlideImage.objects.get(pk=pk)
        except SlideImage.DoesNotExist:
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        except KeyError:
            return error_response('MISSING_PARAMETER', '缺少必要參數：id', status.HTTP_400_BAD_REQUEST)
        serializer = SlideImageSerializer(slide_image)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="更新圖片 (部分更新)",
        request_body=SlideImageSerializer,
        responses={
            200: '成功更新',
            400: '資料格式錯誤',
            404: '找不到圖片',
            403: '無權限更新',
        },
    )
    # [資安修補 HIGH-3] 首頁輪播管理僅限 staff
    @action(methods=['patch'], detail=False,
            authentication_classes=[JWTAuthentication], permission_classes=[IsStaffPermission])
    def change(self, request):
        if not request.user.is_authenticated:
            return error_response('PERMISSION_DENIED', '您沒有權限更新此資料', status.HTTP_403_FORBIDDEN)

        try:
            pk = request.data.get('id')
            slide_image = SlideImage.objects.get(pk=pk)
        except SlideImage.DoesNotExist:
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)

        # 確保將上下文傳遞給序列化器，並允許部分更新
        serializer = SlideImageSerializer(slide_image, data=request.data, partial=True, context={'request': request})
        if serializer.is_valid():
            serializer.save()
            _invalidate_slides_cache()  # [效能修補 M2]
            return Response(serializer.data)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="刪除圖片",
        responses={
            204: '成功刪除',
            404: '找不到圖片',
            403: '無權限刪除',
        },
    )
    # [資安修補 HIGH-3] 首頁輪播管理僅限 staff
    @action(methods=['delete'],detail=False,
            authentication_classes=[JWTAuthentication],permission_classes=[IsStaffPermission])
    def remove(self, request):  # 'destroy' 改名為 'remove'
        if not request.user.is_authenticated:
            return error_response('PERMISSION_DENIED', '您沒有權限刪除此資料', status.HTTP_403_FORBIDDEN)

        try:
            pk = request.data.get('id', None)
            if pk is None:
                return error_response('MISSING_PARAMETER', '缺少必要參數：id', status.HTTP_400_BAD_REQUEST)
            slide_image = SlideImage.objects.get(pk=pk)
        except SlideImage.DoesNotExist:
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)

        slide_image.delete()
        _invalidate_slides_cache()  # [效能修補 M2]
        return Response(status=status.HTTP_204_NO_CONTENT)

    # [資安修補 HIGH-3] 首頁輪播管理僅限 staff
    @action(detail=False, methods=['post'], url_path='switch_active', permission_classes=[IsStaffPermission], authentication_classes=[JWTAuthentication])
    def switch_active(self, request):
        image_id = request.data.get("id")
        try:
            image = SlideImage.objects.get(id=image_id)
            image.active = not image.active
            image.save()
            _invalidate_slides_cache()  # [效能修補 M2]
            return Response({"status": "狀態已切換", "active": image.active}, status=status.HTTP_200_OK)
        except SlideImage.DoesNotExist:
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)