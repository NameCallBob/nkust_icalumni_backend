from rest_framework import status, viewsets, permissions
from rest_framework.response import Response
from rest_framework.decorators import action, authentication_classes, permission_classes
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from apps.private.cookie_auth import CookieJWTAuthentication as JWTAuthentication  # [資安修補 SEC-015] alias 成 cookie-aware 版本，向下相容 header 認證
from apps.picture.models import SelfImage, CompanyImage, ProductImage, PopupAd
from apps.picture.serializer import SelfImageSerializer, CompanyImageSerializer, ProductImageSerializer, PopupAdSerializer
from drf_yasg.utils import swagger_auto_schema
from drf_yasg import openapi
from IC_alumni.permission.admin import IsAdminOrReadOnly
from utils.errors import error_response, validation_error_response

class SelfImageViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @swagger_auto_schema(
        operation_description="取得所有 SelfImage 資料",
        responses={200: SelfImageSerializer(many=True), 401: "未授權的用戶"}
    )
    @action(detail=False, methods=['get'], url_path='all', permission_classes=[permissions.IsAdminUser], authentication_classes=[JWTAuthentication])
    def all(self, request):
        queryset = SelfImage.objects.all().order_by('-priority', '-created_at')
        serializer = SelfImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="取得當前使用者的 SelfImage 資料",
        responses={200: SelfImageSerializer(many=True), 401: "未授權的用戶"}
    )
    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def selfInfo(self, request):
        queryset = SelfImage.objects.filter(member=request.user.member.id).order_by('-priority', '-created_at')
        serializer = SelfImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="創建 SelfImage",
        request_body=SelfImageSerializer,
        responses={201: openapi.Response(
            '成功創建', SelfImageSerializer), 400: '格式錯誤', 401: '未授權'}
    )
    @action(detail=False, methods=['post'], url_path='new', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def new(self, request):
        data = request.data.copy()
        data['member'] = request.user.member.id  # 自動抓取 member 的 ID

        serializer = SelfImageSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="更新 SelfImage",
        request_body=SelfImageSerializer,
        responses={200: '成功更新', 400: '格式錯誤', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['put'], url_path='change', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def change(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者的 SelfImage
            image = SelfImage.objects.get(id=request.data.get("id"), member=request.user.member)
        except (SelfImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        serializer = SelfImageSerializer(image, data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="刪除 SelfImage",
        responses={204: '成功刪除', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['delete'], url_path='delete', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def delete(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者的 SelfImage
            image = SelfImage.objects.get(id=request.data.get("id"), member=request.user.member)
        except (SelfImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        image.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @swagger_auto_schema(
        operation_description="切換 SelfImage 的 active 狀態",
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            properties={
                'id': openapi.Schema(type=openapi.TYPE_INTEGER, description='Image ID')
            },
            required=['id']
        ),
        responses={200: "切換成功", 404: "找不到", 401: "未授權"}
    )
    @action(detail=False, methods=['post'], url_path='switch_active', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def switch_active(self, request):
        image_id = request.data.get("id")
        try:
            # [資安修補 SEC-004] 僅允許切換屬於當前使用者的 SelfImage
            image = SelfImage.objects.get(id=image_id, member=request.user.member)
            image.active = not image.active
            image.save()
            return Response({"status": "狀態已切換", "active": image.active}, status=status.HTTP_200_OK)
        except (SelfImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)


class CompanyImageViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @swagger_auto_schema(
        operation_description="取得所有 CompanyImage 資料",
        responses={200: CompanyImageSerializer(many=True), 401: "未授權"}
    )
    @action(detail=False, methods=['get'], url_path='all', permission_classes=[permissions.IsAdminUser], authentication_classes=[JWTAuthentication])
    def all(self, request):
        queryset = CompanyImage.objects.all().order_by('-priority', '-created_at')
        serializer = CompanyImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="取得當前公司成員的 CompanyImage 資料",
        responses={200: CompanyImageSerializer(many=True), 404: "公司或成員不存在", 401: "未授權"}
    )
    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def selfInfo(self, request):
        from apps.company.models import Company
        try:
            company = Company.objects.get(member=request.user.member)
            queryset = CompanyImage.objects.filter(company=company).order_by('-priority', '-created_at')
            serializer = CompanyImageSerializer(queryset, many=True)
            return Response(serializer.data)
        except Company.DoesNotExist:
            return error_response('NOT_FOUND', '公司不存在', status.HTTP_404_NOT_FOUND)
        except AttributeError:
            return error_response('NOT_FOUND', '成員資訊無法取得', status.HTTP_404_NOT_FOUND)

    @swagger_auto_schema(
        operation_description="創建 CompanyImage",
        request_body=CompanyImageSerializer,
        responses={201: openapi.Response(
            '成功創建', CompanyImageSerializer), 400: '格式錯誤', 404: '公司或成員不存在', 401: '未授權'}
    )
    @action(detail=False, methods=['post'], url_path='new', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def new(self, request):
        from apps.company.models import Company
        try:
            company = Company.objects.get(member=request.user.member)
            data = request.data.copy()
            data['company'] = company.id  # 自動抓取 company 的 ID
            serializer = CompanyImageSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            return validation_error_response(serializer.errors)
        except Company.DoesNotExist:
            return error_response('NOT_FOUND', '公司不存在', status.HTTP_404_NOT_FOUND)
        except AttributeError:
            return error_response('NOT_FOUND', '成員資訊無法取得', status.HTTP_404_NOT_FOUND)

    @swagger_auto_schema(
        operation_description="更新 CompanyImage",
        request_body=CompanyImageSerializer,
        responses={200: '成功更新', 400: '格式錯誤', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['put'], url_path='change', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def change(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者公司的 CompanyImage
            image = CompanyImage.objects.get(id=request.data.get("id"), company__member=request.user.member)
        except (CompanyImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的圖片', status.HTTP_404_NOT_FOUND)
        serializer = CompanyImageSerializer(image, data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="刪除 CompanyImage",
        responses={204: '成功刪除', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['delete'], url_path='delete', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def delete(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者公司的 CompanyImage
            image = CompanyImage.objects.get(id=request.data.get("id"), company__member=request.user.member)
        except (CompanyImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的圖片', status.HTTP_404_NOT_FOUND)
        image.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @swagger_auto_schema(
        operation_description="切換 CompanyImage 的 active 狀態",
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            properties={
                'id': openapi.Schema(type=openapi.TYPE_INTEGER, description='Image ID')
            },
            required=['id']
        ),
        responses={200: "切換成功", 404: "找不到", 401: "未授權"}
    )
    @action(detail=False, methods=['post'], url_path='switch_active', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def switch_active(self, request):
        image_id = request.data.get("id")
        try:
            # [資安修補 SEC-004] 僅允許切換屬於當前使用者公司的 CompanyImage
            image = CompanyImage.objects.get(id=image_id, company__member=request.user.member)
            image.active = not image.active
            image.save()
            return Response({"status": "狀態已切換", "active": image.active}, status=status.HTTP_200_OK)
        except (CompanyImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的圖片', status.HTTP_404_NOT_FOUND)


class ProductImageViewSet(viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @swagger_auto_schema(
        operation_description="取得所有 ProductImage 資料",
        responses={200: ProductImageSerializer(many=True), 401: "未授權"}
    )
    # [資安修補 SEC-010] 與 SelfImage/CompanyImage 的 all 一致改為僅管理員，避免一般登入者讀取全平台產品圖。
    @action(detail=False, methods=['get'], url_path='all', permission_classes=[permissions.IsAdminUser], authentication_classes=[JWTAuthentication])
    def all(self, request):
        queryset = ProductImage.objects.all().order_by('-priority', '-created_at')
        serializer = ProductImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="取得當前公司成員的 ProdcutImage 資料",
        responses={200: CompanyImageSerializer(many=True), 401: "未授權"}
    )
    @action(detail=False, methods=['get'], permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def selfInfo(self, request):
        from apps.company.models import Company
        queryset = ProductImage.objects.filter(
            company=Company.objects.get(member=request.user.member)).order_by('-priority', '-created_at')
        serializer = ProductImageSerializer(queryset, many=True)
        return Response(serializer.data)

    @swagger_auto_schema(
        operation_description="創建 ProductImage",
        request_body=ProductImageSerializer,
        responses={201: openapi.Response(
            '成功創建', ProductImageSerializer), 400: '格式錯誤', 401: '未授權'}
    )
    @action(detail=False, methods=['post'], url_path='new', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def new(self, request):
        data = request.data.copy()
        product_id = request.data.get('product_id')  # 前端傳遞的產品 ID 使用 `product_id`
        # [資安修補 SEC-005] 僅允許將圖片掛到屬於當前使用者公司的產品，
        # 避免信任前端 product_id 造成跨租戶資料注入。
        from apps.product.models import Product
        try:
            product = Product.objects.get(id=product_id, company__member=request.user.member)
        except (Product.DoesNotExist, AttributeError, ValueError, TypeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        data['product'] = product.id
        serializer = ProductImageSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="更新 ProductImage",
        request_body=ProductImageSerializer,
        responses={200: '成功更新', 400: '格式錯誤', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['put'], url_path='change', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def change(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者公司產品的 ProductImage
            image = ProductImage.objects.get(id=request.data.get("id"), product__company__member=request.user.member)
        except (ProductImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        serializer = ProductImageSerializer(image, data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return validation_error_response(serializer.errors)

    @swagger_auto_schema(
        operation_description="刪除 ProductImage",
        responses={204: '成功刪除', 404: '找不到', 401: '未授權'}
    )
    @action(detail=False, methods=['delete'], url_path='delete', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def delete(self, request):
        try:
            # [資安修補 HIGH-2] 僅允許操作屬於當前使用者公司產品的 ProductImage
            image = ProductImage.objects.get(id=request.data.get("id"), product__company__member=request.user.member)
        except (ProductImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)
        image.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @swagger_auto_schema(
        operation_description="切換 ProductImage 的 active 狀態",
        request_body=openapi.Schema(
            type=openapi.TYPE_OBJECT,
            properties={
                'id': openapi.Schema(type=openapi.TYPE_INTEGER, description='Image ID')
            },
            required=['id']
        ),
        responses={200: "切換成功", 404: "找不到", 401: "未授權"}
    )
    @action(detail=False, methods=['post'], url_path='switch_active', permission_classes=[permissions.IsAuthenticated], authentication_classes=[JWTAuthentication])
    def switch_active(self, request):
        image_id = request.data.get("id")
        try:
            # [資安修補 SEC-004] 僅允許切換屬於當前使用者公司產品的 ProductImage
            image = ProductImage.objects.get(id=image_id, product__company__member=request.user.member)
            image.active = not image.active
            image.save()
            return Response({"status": "狀態已切換", "active": image.active}, status=status.HTTP_200_OK)
        except (ProductImage.DoesNotExist, AttributeError):
            return error_response('NOT_FOUND', '找不到指定的資料', status.HTTP_404_NOT_FOUND)


class PopupAdViewSet(viewsets.ModelViewSet):
    queryset = PopupAd.objects.all()
    serializer_class = PopupAdSerializer
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAdminOrReadOnly]  # 預設權限為任何人可讀取
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get_queryset(self):
        queryset = super().get_queryset().order_by('-priority', '-created_at')
        active = self.request.query_params.get('active')  # 從查詢參數中獲取 `active`
        if active is not None:
            queryset = queryset.filter(active=active.lower() == 'true')
        return queryset

    # 自訂操作來啟用/停用廣告（需管理員權限）
    @action(detail=True, methods=['patch'], permission_classes=[permissions.IsAdminUser])
    def toggle_active(self, request, pk=None):
        popup_ad = self.get_object()
        popup_ad.active = not popup_ad.active
        popup_ad.save()
        serializer = self.get_serializer(popup_ad)
        return Response(serializer.data)
