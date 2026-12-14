"""
dwellora — Building, BuildingPolicy, Floor, Room, Bed models.

Hierarchy:  Building → Floor → Room → Bed

Availability is NOT stored as a static field on Bed.
It is derived at query time from the Allocation table (date-range logic).
The bed.status column reflects physical state only
(available | maintenance | retired).
"""

from app.extensions import db
from app.models.mixins import TimestampMixin

GENDER_POLICY  = ("male", "female", "mixed")
ROOM_TYPES     = ("single", "double", "triple", "quad", "dormitory")
ROOM_STATUS    = ("active", "maintenance", "inactive")
# Physical bed states: available | occupied | under_maintenance | reserved
BED_STATUS     = ("available", "occupied", "under_maintenance", "reserved")


# =========================================================================== #
# Building                                                                     #
# =========================================================================== #

class Building(TimestampMixin, db.Model):
    """A physical accommodation building."""

    __tablename__ = "buildings"

    id              = db.Column(db.Integer, primary_key=True)
    building_name   = db.Column(db.String(120), nullable=False, unique=True)
    building_code   = db.Column(db.String(40),  nullable=True, unique=True)
    building_type   = db.Column(db.String(30),  nullable=True)
    total_floors    = db.Column(db.Integer,     nullable=True)
    capacity        = db.Column(db.Integer,     nullable=True)
    amenities       = db.Column(db.Text,         nullable=True)
    address         = db.Column(db.String(300), nullable=True)
    worksite        = db.Column(db.String(150), nullable=True, index=True)
    gender_policy   = db.Column(db.String(10),  nullable=False, default="mixed")
    description     = db.Column(db.Text,         nullable=True)
    is_active       = db.Column(db.Boolean,      nullable=False, default=True, index=True)

    # Relationships
    floors   = db.relationship("Floor",           back_populates="building", lazy="dynamic", cascade="all, delete-orphan")
    policies = db.relationship("BuildingPolicy",  back_populates="building", lazy="dynamic", cascade="all, delete-orphan")
    manager_assignments = db.relationship("ManagerBuilding", back_populates="building", lazy="dynamic", cascade="all, delete-orphan")

    __table_args__ = (
        db.CheckConstraint(
            "gender_policy IN ('male','female','mixed')",
            name="ck_buildings_gender_policy",
        ),
    )

    def __repr__(self) -> str:
        return f"<Building id={self.id} name={self.building_name!r}>"


# =========================================================================== #
# BuildingPolicy                                                               #
# =========================================================================== #

class BuildingPolicy(db.Model):
    """
    Key-value policy rules attached to a building.

    Examples:
        policy_key = 'min_contract_months', policy_value = '3'
        policy_key = 'guest_allowed',       policy_value = 'false'
        policy_key = 'max_occupants',        policy_value = '200'
    """

    __tablename__ = "building_policies"

    id           = db.Column(db.Integer, primary_key=True)
    building_id  = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    policy_key   = db.Column(db.String(80),  nullable=False)
    policy_value = db.Column(db.String(255), nullable=False)
    description  = db.Column(db.String(300), nullable=True)

    building = db.relationship("Building", back_populates="policies")

    __table_args__ = (
        db.UniqueConstraint("building_id", "policy_key", name="uq_building_policy_key"),
    )

    def __repr__(self) -> str:
        return f"<BuildingPolicy building={self.building_id} {self.policy_key}={self.policy_value!r}>"


# =========================================================================== #
# Floor                                                                        #
# =========================================================================== #

class Floor(db.Model):
    """A floor within a building."""

    __tablename__ = "floors"

    id           = db.Column(db.Integer, primary_key=True)
    building_id  = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    floor_number = db.Column(db.Integer,     nullable=False)
    floor_name   = db.Column(db.String(80),  nullable=True)   # e.g. "Ground", "Mezzanine"

    # Relationships
    building = db.relationship("Building", back_populates="floors")
    rooms    = db.relationship("Room", back_populates="floor", lazy="dynamic", cascade="all, delete-orphan")

    __table_args__ = (
        db.UniqueConstraint("building_id", "floor_number", name="uq_floor_per_building"),
    )

    def __repr__(self) -> str:
        return f"<Floor building={self.building_id} floor={self.floor_number}>"


# =========================================================================== #
# Room                                                                         #
# =========================================================================== #

class Room(TimestampMixin, db.Model):
    """A room on a floor."""

    __tablename__ = "rooms"

    id                 = db.Column(db.Integer, primary_key=True)
    floor_id           = db.Column(
        db.Integer,
        db.ForeignKey("floors.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    room_number        = db.Column(db.String(20),  nullable=False)
    room_type          = db.Column(db.String(20),  nullable=False, default="single", index=True)
    capacity           = db.Column(db.Integer,     nullable=False, default=1)
    amenities          = db.Column(db.Text,         nullable=True)   # comma-separated or JSON string
    gender_eligibility = db.Column(db.String(10),  nullable=False, default="mixed", index=True)
    monthly_rent       = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    status             = db.Column(db.String(20),  nullable=False, default="active", index=True)
    description        = db.Column(db.Text,         nullable=True)

    # Relationships
    floor  = db.relationship("Floor", back_populates="rooms")
    beds   = db.relationship("Bed",   back_populates="room", lazy="dynamic", cascade="all, delete-orphan")
    maintenance_requests = db.relationship(
        "MaintenanceRequest", back_populates="room", lazy="dynamic"
    )

    __table_args__ = (
        db.UniqueConstraint("floor_id", "room_number", name="uq_room_per_floor"),
        db.CheckConstraint(
            "room_type IN ('single','double','triple','quad','dormitory')",
            name="ck_rooms_room_type",
        ),
        db.CheckConstraint(
            "gender_eligibility IN ('male','female','mixed')",
            name="ck_rooms_gender_eligibility",
        ),
        db.CheckConstraint(
            "status IN ('active','maintenance','inactive')",
            name="ck_rooms_status",
        ),
        db.CheckConstraint(
            "capacity >= 1",
            name="ck_rooms_capacity_positive",
        ),
        db.CheckConstraint(
            "monthly_rent >= 0",
            name="ck_rooms_rent_nonneg",
        ),
    )

    def __repr__(self) -> str:
        return f"<Room floor={self.floor_id} number={self.room_number!r} type={self.room_type!r}>"


# =========================================================================== #
# Bed                                                                          #
# =========================================================================== #

class Bed(db.Model):
    """
    An individual bed inside a room.

    IMPORTANT: bed.status reflects PHYSICAL state only (available | maintenance | retired).
    Logical availability (is this bed free on date X?) is always derived
    from the Allocation table using date-range queries — never from this column alone.
    """

    __tablename__ = "beds"

    id         = db.Column(db.Integer, primary_key=True)
    room_id    = db.Column(
        db.Integer,
        db.ForeignKey("rooms.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    bed_number = db.Column(db.String(10), nullable=False)
    status     = db.Column(db.String(20), nullable=False, default="available", index=True)

    # Relationships
    room        = db.relationship("Room", back_populates="beds")
    allocations = db.relationship(
        "Allocation", back_populates="bed", lazy="dynamic"
    )
    allocation_requests = db.relationship(
        "AllocationRequest", back_populates="requested_bed", lazy="dynamic",
        foreign_keys="AllocationRequest.requested_bed_id",
    )

    __table_args__ = (
        db.UniqueConstraint("room_id", "bed_number", name="uq_bed_per_room"),
        db.CheckConstraint(
            "status IN ('available','occupied','under_maintenance','reserved')",
            name="ck_beds_status",
        ),
    )

    def __repr__(self) -> str:
        return f"<Bed room={self.room_id} bed={self.bed_number!r} status={self.status!r}>"


# =========================================================================== #
# ManagerBuilding (Building-level RBAC assignment)                             #
# =========================================================================== #

class ManagerBuilding(db.Model):
    """Maps an Accommodation Manager user to specific assigned buildings."""

    __tablename__ = "manager_buildings"

    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    building_id = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user     = db.relationship("User",     back_populates="building_assignments")
    building = db.relationship("Building", back_populates="manager_assignments")

    __table_args__ = (
        db.UniqueConstraint("user_id", "building_id", name="uq_manager_building"),
    )

    def __repr__(self) -> str:
        return f"<ManagerBuilding user={self.user_id} building={self.building_id}>"
