"""
dwellora — Models package.

Import every model here so that:
  1. Flask-Migrate / Alembic can auto-detect all tables.
  2. Any module that does `from app.models import User` works without
     knowing which sub-module the class lives in.
"""

from app.models.user         import User          # noqa: F401
from app.models.employee     import Employee      # noqa: F401
from app.models.building     import (             # noqa: F401
    Building,
    BuildingPolicy,
    Floor,
    Room,
    Bed,
    ManagerBuilding,
)
from app.models.allocation   import (             # noqa: F401
    AllocationRequest,
    Allocation,
    AllocationHistory,
)
from app.models.inventory    import InventoryHandover   # noqa: F401
from app.models.maintenance  import (             # noqa: F401
    Technician,
    MaintenanceRequest,
    MaintenanceAssignment,
    MaintenanceHistory,
)
from app.models.billing      import (             # noqa: F401
    RentConfiguration,
    MonthlyCharge,
    Statement,
)
from app.models.hiring       import HiringPlan    # noqa: F401
from app.models.document     import Document      # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.announcement import Announcement, AnnouncementReceipt  # noqa: F401
from app.models.audit        import AuditLog      # noqa: F401

__all__ = [
    "User",
    "Employee",
    "Building",
    "BuildingPolicy",
    "Floor",
    "Room",
    "Bed",
    "ManagerBuilding",
    "AllocationRequest",
    "Allocation",
    "AllocationHistory",
    "InventoryHandover",
    "Technician",
    "MaintenanceRequest",
    "MaintenanceAssignment",
    "MaintenanceHistory",
    "RentConfiguration",
    "MonthlyCharge",
    "Statement",
    "HiringPlan",
    "Document",
    "Notification",
    "Announcement",
    "AnnouncementReceipt",
    "AuditLog",
]
