"""Authentication endpoints with Redis-backed throttling on sensitive operations."""
from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.models.user import User
from app.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, RegisterResponse, TokenResponse
from app.schemas.user import UserResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"])
_auth_limit = Depends(rate_limit("auth", settings.RATE_LIMIT_AUTH_PER_WINDOW))


@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED, dependencies=[_auth_limit])
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> RegisterResponse:
    user, tokens = AuthService(db).register(
        email=payload.email, password=payload.password, full_name=payload.full_name
    )
    return RegisterResponse(user=UserResponse.model_validate(user), tokens=tokens)


@router.post("/login", response_model=TokenResponse, dependencies=[_auth_limit])
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    _, tokens = AuthService(db).login(email=payload.email, password=payload.password)
    return tokens


@router.post("/refresh", response_model=TokenResponse, dependencies=[_auth_limit])
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)) -> TokenResponse:
    return AuthService(db).refresh(refresh_token=payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[_auth_limit])
def logout(payload: RefreshRequest, db: Session = Depends(get_db)) -> None:
    AuthService(db).logout(refresh_token=payload.refresh_token)


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(current_user)
