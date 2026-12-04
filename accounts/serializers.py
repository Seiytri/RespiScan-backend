from copy import copy

from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from storage.service import get_signed_url

User = get_user_model()

def validate_new_password(password, user, field="password"):
    if not isinstance(password, str) or not password:
        raise serializers.ValidationError({field: ["A password is required."]})
    try:
        validate_password(password, user)
    except ValidationError as exc:
        raise serializers.ValidationError({field: exc.messages}) from exc


class UserSerializer(serializers.ModelSerializer):
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'role', 'title', 'department', 'license_number', 'bio', 'first_name', 'last_name', 'avatar_url']
        read_only_fields = ['id', 'role']

    def get_avatar_url(self, obj):
        if obj.avatar_url:
            return obj.avatar_url
        if obj.avatar_path:
            try:
                return get_signed_url("respiscan-scans", obj.avatar_path, expires_in=2592000)
            except Exception:
                return None
        return None


class EmployeeSerializer(serializers.ModelSerializer):
    """Full serializer for admin CRUD on employee accounts."""
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name',
            'role', 'title', 'department', 'license_number', 'bio',
            'is_active', 'date_joined', 'password', 'avatar_url',
        ]
        read_only_fields = ['id', 'date_joined']

    def get_avatar_url(self, obj):
        if obj.avatar_url:
            return obj.avatar_url
        if obj.avatar_path:
            try:
                return get_signed_url("respiscan-scans", obj.avatar_path, expires_in=2592000)
            except Exception:
                return None
        return None

    def validate(self, attrs):
        if self.instance is None and 'password' not in attrs:
            raise serializers.ValidationError({'password': 'This field is required.'})
        if 'password' in attrs:
            user = copy(self.instance) if self.instance is not None else User()
            for field, value in attrs.items():
                if field != 'password':
                    setattr(user, field, value)
            validate_new_password(attrs['password'], user)
        return attrs

    def create(self, validated_data):
        password = validated_data.pop('password')
        user = User(**validated_data)
        if user.role == 'admin':
            user.is_staff = True
        user.set_password(password)
        user.save()
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if instance.role == 'admin':
            instance.is_staff = True
        elif not instance.is_superuser:
            instance.is_staff = False
        if password:
            instance.set_password(password)
        instance.save()
        return instance

class SignupSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    class Meta:
        model = User
        fields = ['username', 'email', 'password', 'first_name', 'last_name']

    def validate(self, attrs):
        validate_new_password(attrs["password"], User(**attrs))
        return attrs

    def create(self, validated_data):
        user = User.objects.create_user(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            password=validated_data['password'],
            role='staff',  # Always default — admin accounts via Django admin or admin-only endpoints only
            first_name=validated_data.get('first_name', ''),
            last_name=validated_data.get('last_name', '')
        )
        user.is_active = False
        user.save()
        return user

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    role = serializers.ChoiceField(
        choices=(*User.ROLE_CHOICES, ('employee', 'Employee')),
        required=False,
        allow_null=True,
        help_text="Optional: if provided, the backend will reject login if the user's role does not match."
    )
