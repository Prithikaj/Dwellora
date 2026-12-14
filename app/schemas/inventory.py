"""
dwellora — Pydantic schemas for Phase 4 inventory management.

Covers: Building, BuildingPolicy, Floor, Room, Bed.
All schemas validate input coming from JSON request bodies.
"""

from __future__ import annotations

from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# =========================================================================== #
# Constants (mirror model-level values)                                        #
# =========================================================================== #

GENDER_POLICY_VALUES = ("male", "female", "mixed")
ROOM_TYPE_VALUES     = ("single", "double", "triple", "quad", "dormitory")
ROOM_STATUS_VALUES   = ("active", "maintenance", "inactive")
BED_STATUS_VALUES    = ("available", "occupied", "under_maintenance", "reserved")


# =========================================================================== #
# Building schemas                                                             #
# =========================================================================== #

class BuildingCreate(BaseModel):
    building_name: str  = Field(..., min_length=2, max_length=120)
    building_code: Optional[str] = Field(None, max_length=40)
    building_type: Optional[str] = Field(None, max_length=30)
    total_floors:  Optional[int] = Field(None, ge=1, le=200)
    capacity:      Optional[int] = Field(None, ge=1, le=50000)
    amenities:     Optional[str] = None
    address:       Optional[str] = Field(None, max_length=300)
    worksite:      Optional[str] = Field(None, max_length=150)
    gender_policy: str           = Field("mixed")
    description:   Optional[str] = None
    is_active:     bool          = True

    @field_validator("gender_policy")
    @classmethod
    def validate_gender_policy(cls, v: str) -> str:
        if v not in GENDER_POLICY_VALUES:
            raise ValueError(f"gender_policy must be one of {GENDER_POLICY_VALUES}")
        return v


class BuildingUpdate(BaseModel):
    building_name: Optional[str] = Field(None, min_length=2, max_length=120)
    building_code: Optional[str] = Field(None, max_length=40)
    building_type: Optional[str] = Field(None, max_length=30)
    total_floors:  Optional[int] = Field(None, ge=1, le=200)
    capacity:      Optional[int] = Field(None, ge=1, le=50000)
    amenities:     Optional[str] = None
    address:       Optional[str] = Field(None, max_length=300)
    worksite:      Optional[str] = Field(None, max_length=150)
    gender_policy: Optional[str] = None
    description:   Optional[str] = None
    is_active:     Optional[bool] = None

    @field_validator("gender_policy")
    @classmethod
    def validate_gender_policy(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in GENDER_POLICY_VALUES:
            raise ValueError(f"gender_policy must be one of {GENDER_POLICY_VALUES}")
        return v


# =========================================================================== #
# BuildingPolicy schemas                                                       #
# =========================================================================== #

class PolicyCreate(BaseModel):
    policy_key:   str = Field(..., min_length=1, max_length=80)
    policy_value: str = Field(..., min_length=1, max_length=255)
    description:  Optional[str] = Field(None, max_length=300)

    @field_validator("policy_key")
    @classmethod
    def validate_key(cls, v: str) -> str:
        # Normalise to snake_case-friendly key
        return v.strip().lower().replace(" ", "_")


class PolicyUpdate(BaseModel):
    policy_value: Optional[str] = Field(None, min_length=1, max_length=255)
    description:  Optional[str] = Field(None, max_length=300)


# =========================================================================== #
# Floor schemas                                                                #
# =========================================================================== #

class FloorCreate(BaseModel):
    floor_number: int            = Field(..., ge=-5, le=200)
    floor_name:   Optional[str] = Field(None, max_length=80)


class FloorUpdate(BaseModel):
    floor_name: Optional[str] = Field(None, max_length=80)


# =========================================================================== #
# Room schemas                                                                 #
# =========================================================================== #

class RoomCreate(BaseModel):
    room_number:        str            = Field(..., min_length=1, max_length=20)
    room_type:          str            = Field("single")
    capacity:           int            = Field(..., ge=1, le=50)
    amenities:          Optional[str] = None   # comma-separated or free text
    gender_eligibility: str            = Field("mixed")
    monthly_rent:       Decimal        = Field(..., ge=Decimal("0"))
    status:             str            = Field("active")
    description:        Optional[str] = None

    @field_validator("room_type")
    @classmethod
    def validate_room_type(cls, v: str) -> str:
        if v not in ROOM_TYPE_VALUES:
            raise ValueError(f"room_type must be one of {ROOM_TYPE_VALUES}")
        return v

    @field_validator("gender_eligibility")
    @classmethod
    def validate_gender_eligibility(cls, v: str) -> str:
        if v not in GENDER_POLICY_VALUES:
            raise ValueError(f"gender_eligibility must be one of {GENDER_POLICY_VALUES}")
        return v

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in ROOM_STATUS_VALUES:
            raise ValueError(f"status must be one of {ROOM_STATUS_VALUES}")
        return v


class RoomUpdate(BaseModel):
    room_number:        Optional[str]     = Field(None, min_length=1, max_length=20)
    room_type:          Optional[str]     = None
    capacity:           Optional[int]     = Field(None, ge=1, le=50)
    amenities:          Optional[str]     = None
    gender_eligibility: Optional[str]     = None
    monthly_rent:       Optional[Decimal] = Field(None, ge=Decimal("0"))
    status:             Optional[str]     = None
    description:        Optional[str]     = None

    @field_validator("room_type")
    @classmethod
    def validate_room_type(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ROOM_TYPE_VALUES:
            raise ValueError(f"room_type must be one of {ROOM_TYPE_VALUES}")
        return v

    @field_validator("gender_eligibility")
    @classmethod
    def validate_gender_eligibility(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in GENDER_POLICY_VALUES:
            raise ValueError(f"gender_eligibility must be one of {GENDER_POLICY_VALUES}")
        return v

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ROOM_STATUS_VALUES:
            raise ValueError(f"status must be one of {ROOM_STATUS_VALUES}")
        return v


# =========================================================================== #
# Bed schemas                                                                  #
# =========================================================================== #

class BedCreate(BaseModel):
    bed_number: str = Field(..., min_length=1, max_length=10)
    status:     str = Field("available")

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in BED_STATUS_VALUES:
            raise ValueError(f"status must be one of {BED_STATUS_VALUES}")
        return v


class BedUpdate(BaseModel):
    bed_number: Optional[str] = Field(None, min_length=1, max_length=10)
    status:     Optional[str] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in BED_STATUS_VALUES:
            raise ValueError(f"status must be one of {BED_STATUS_VALUES}")
        return v


# =========================================================================== #
# Shared pagination / filter query params                                      #
# =========================================================================== #

class PaginationParams(BaseModel):
    page:     int = Field(1, ge=1)
    per_page: int = Field(20, ge=1, le=100)
