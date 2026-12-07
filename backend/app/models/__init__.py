"""SQLAlchemy ORM models. Importing the package registers all models with metadata."""

from app.models.account import Account, AccountArchive  # noqa: F401
from app.models.app_setting import AppSetting  # noqa: F401
from app.models.cash import CashLine, CashTransaction  # noqa: F401
from app.models.journal import JournalEntry, JournalLine  # noqa: F401
from app.models.approval import ApprovalRequest  # noqa: F401
from app.models.asset import (  # noqa: F401
    AssetCategory,
    AssetChange,
    AssetDepreciation,
    DepreciationRun,
    FixedAsset,
)
from app.models.attachment import Attachment  # noqa: F401
from app.models.attendance import Attendance, OvertimeEntry  # noqa: F401
from app.models.audit import AuditLog  # noqa: F401
from app.models.budget import Budget, BudgetTransfer  # noqa: F401
from app.models.chat import ChatChannel, ChatChannelMember, ChatMessage  # noqa: F401
from app.models.comment import CommentMention, EntityComment  # noqa: F401
from app.models.feedback import Feedback  # noqa: F401
from app.models.login_event import ActionLog, LoginEvent  # noqa: F401
from app.models.push import PushDelivered, PushSubscription, VapidKeypair  # noqa: F401
from app.models.custom_role import CustomRole  # noqa: F401
from app.models.crm import Activity, Customer, Reminder  # noqa: F401
from app.models.customer_po import CustomerPO  # noqa: F401
from app.models.daily_log import DailyLog  # noqa: F401
from app.models.employee import Employee  # noqa: F401
from app.models.commission import CommissionAmount, CommissionClaim  # noqa: F401
from app.models.finance import Invoice, LedgerEntry, Payment  # noqa: F401
from app.models.import_run import ImportedRecord, ImportRun  # noqa: F401
from app.models.inventory import InventoryItem, InventoryMovement, StockAllocation  # noqa: F401
from app.models.master import PayComponent, TaxType  # noqa: F401
from app.models.operation import DeliveryOrder, Drawing, Project, WorkOrder  # noqa: F401
from app.models.payment_claim import PaymentClaim  # noqa: F401
from app.models.price_request import PriceRequest  # noqa: F401
from app.models.purchasing import (  # noqa: F401
    GoodsReceipt,
    PurchaseRequest,
    QCReport,
    RFQ,
    Supplier,
    SupplierPO,
    SupplierPayment,
)
from app.models.quotation import Product, Quotation, QuotationItem  # noqa: F401
from app.models.salary import Salary  # noqa: F401
from app.models.sales_target import SalesTarget  # noqa: F401
from app.models.tag import Tag, UserTagLink  # noqa: F401
from app.models.user import User  # noqa: F401
