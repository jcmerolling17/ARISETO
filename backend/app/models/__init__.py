"""Importing this package registers every table on Base.metadata."""

from app.models.alert import AlertRule, Notification, WeatherAlert
from app.models.barangay import Barangay
from app.models.chat import ChatIntent, ChatMessage, ChatSession
from app.models.crop import Crop, CropCycle, CropVariety
from app.models.crop_calendar import CalendarTemplateTask, CropActivity
from app.models.disease import Diagnosis, Disease, Treatment
from app.models.expense import Expense, ExpenseCategory, HarvestRecord
from app.models.farm import Farm, FarmAssignment
from app.models.field import FarmField
from app.models.invitation import FarmInvitation, FarmInvitationAttempt
from app.models.past_harvest import PastHarvest
from app.models.user import User
from app.models.weather import WeatherLog

__all__ = [
    "AlertRule",
    "Barangay",
    "CalendarTemplateTask",
    "ChatIntent",
    "ChatMessage",
    "ChatSession",
    "Crop",
    "CropActivity",
    "CropCycle",
    "CropVariety",
    "Diagnosis",
    "Disease",
    "Expense",
    "ExpenseCategory",
    "Farm",
    "FarmAssignment",
    "FarmField",
    "FarmInvitation",
    "FarmInvitationAttempt",
    "HarvestRecord",
    "Notification",
    "PastHarvest",
    "Treatment",
    "User",
    "WeatherAlert",
    "WeatherLog",
]
