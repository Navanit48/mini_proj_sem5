"""AidFlow AI - User Schemas"""
from pydantic import BaseModel, Field
from typing import Optional
from datetime import date, datetime


class UserRegister(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024, repr=False)
    full_name: str = Field(max_length=256)


class UserLogin(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class UserProfileUpdate(BaseModel, extra="forbid", allow_inf_nan=False, str_max_length=256):
    full_name: Optional[str] = None
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    state: Optional[str] = None
    district: Optional[str] = None
    occupation: Optional[str] = None
    category: Optional[str] = None  # SC/ST/OBC/General
    annual_income: Optional[float] = None
    land_holding_acres: Optional[float] = None
    is_bpl: Optional[bool] = None
    is_disabled: Optional[bool] = None


class UserProfileResponse(BaseModel):
    id: str
    user_id: str
    full_name: Optional[str] = None
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    state: Optional[str] = None
    district: Optional[str] = None
    occupation: Optional[str] = None
    category: Optional[str] = None
    annual_income: Optional[float] = None
    land_holding_acres: Optional[float] = None
    is_bpl: Optional[bool] = None
    is_disabled: Optional[bool] = None
    updated_at: Optional[datetime] = None


class AuthResponse(BaseModel):
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    user_id: str
    email: str
