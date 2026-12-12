"""
dwellora — Pydantic v2 schemas for Phase 6 employee management.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

SHIFT_VALUES  = ("morning", "afternoon", "night", "rotating")
GENDER_VALUES = ("male", "female")


class EmployeeCreate(BaseModel):
    """Create an employee. Either user_id OR (email + password) must be supplied."""
    employee_code:       str            = Field(..., min_length=1, max_length=30)
    full_name:           str            = Field(..., min_length=2, max_length=150)
    gender:              str
    # Optional HR fields
    phone:               Optional[str]  = Field(None, max_length=30)
    nationality:         Optional[str]  = Field(None, max_length=80)
    department:          Optional[str]  = Field(None, max_length=100)
    designation:         Optional[str]  = Field(None, max_length=100)
    worksite:            Optional[str]  = Field(None, max_length=150)
    shift_timing:        Optional[str]  = None
    contract_start_date: Optional[date] = None
    contract_end_date:   Optional[date] = None
    visa_expiry_date:    Optional[date] = None
    id_expiry_date:      Optional[date] = None
    # User link: either existing user_id OR new email+password
    user_id:  Optional[int] = None
    email:    Optional[str] = Field(None, max_length=254)
    password: Optional[str] = Field(None, min_length=8)

    @field_validator("gender")
    @classmethod
    def validate_gender(cls, v: str) -> str:
        if v not in GENDER_VALUES:
            raise ValueError(f"gender must be one of {GENDER_VALUES}")
        return v

    @field_validator("shift_timing")
    @classmethod
    def validate_shift(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in SHIFT_VALUES:
            raise ValueError(f"shift_timing must be one of {SHIFT_VALUES}")
        return v

    @model_validator(mode="after")
    def validate_user_link(self) -> "EmployeeCreate":
        if not self.user_id and not self.email:
            raise ValueError("Either user_id or email (+ password) must be provided.")
        if self.email and not self.password:
            raise ValueError("password is required when creating a new user.")
        return self

    @model_validator(mode="after")
    def validate_contract_dates(self) -> "EmployeeCreate":
        if self.contract_start_date and self.contract_end_date:
            if self.contract_end_date < self.contract_start_date:
                raise ValueError("contract_end_date must not precede contract_start_date.")
        return self


class EmployeeUpdate(BaseModel):
    employee_code:       Optional[str]  = Field(None, min_length=1, max_length=30)
    full_name:           Optional[str]  = Field(None, min_length=2, max_length=150)
    gender:              Optional[str]  = None
    phone:               Optional[str]  = Field(None, max_length=30)
    nationality:         Optional[str]  = Field(None, max_length=80)
    department:          Optional[str]  = Field(None, max_length=100)
    designation:         Optional[str]  = Field(None, max_length=100)
    worksite:            Optional[str]  = Field(None, max_length=150)
    shift_timing:        Optional[str]  = None
    contract_start_date: Optional[date] = None
    contract_end_date:   Optional[date] = None
    visa_expiry_date:    Optional[date] = None
    id_expiry_date:      Optional[date] = None

    @field_validator("gender")
    @classmethod
    def validate_gender(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in GENDER_VALUES:
            raise ValueError(f"gender must be one of {GENDER_VALUES}")
        return v

    @field_validator("shift_timing")
    @classmethod
    def validate_shift(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in SHIFT_VALUES:
            raise ValueError(f"shift_timing must be one of {SHIFT_VALUES}")
        return v

    @model_validator(mode="after")
    def validate_contract_dates(self) -> "EmployeeUpdate":
        if self.contract_start_date and self.contract_end_date:
            if self.contract_end_date < self.contract_start_date:
                raise ValueError("contract_end_date must not precede contract_start_date.")
        return self
