"""Vocabulaire du domaine partagé par les agents, les garde-fous et la base."""

from enum import StrEnum


class Approach(StrEnum):
    UNDECIDED = "undecided"
    PREDICTIVE = "predictive"
    ADAPTIVE = "adaptive"
    HYBRID = "hybrid"


class ActionClass(StrEnum):
    """Classe d'une action, au cœur de la politique d'autonomie (principe 4)."""

    READ = "read"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"


class Autonomy(StrEnum):
    """Niveaux de l'annexe X3, du plus autonome au moins autonome."""

    AUTOMATION = "automation"
    ASSISTANCE = "assistance"
    AUGMENTATION = "augmentation"


class WorkStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting"
    DONE = "done"
    CANCELLED = "cancelled"


class RiskStatus(StrEnum):
    IDENTIFIED = "identified"
    MITIGATING = "mitigating"
    CLOSED = "closed"


class DecisionStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    MODIFIED = "modified"
    REJECTED = "rejected"


class ObstacleStatus(StrEnum):
    OPEN = "open"  # quelqu'un doit agir : le détenteur
    TO_CONFIRM = "to_confirm"  # annoncé débloqué, la personne bloquée doit le confirmer
    RESOLVED = "resolved"


class ObstacleStep(StrEnum):
    """Étapes de l'histoire d'un obstacle, jamais réécrites."""

    REPORTED = "reported"
    HANDED = "handed"
    RETURNED = "returned"
    RELEASED = "released"
    CONFIRMED = "confirmed"
    REOPENED = "reopened"
    COMMENTED = "commented"


class MemberRole(StrEnum):
    """Rôles d'un compte; ce que chacun peut valider est dans config/autonomy.yaml."""

    TEAM_MEMBER = "team_member"
    PROJECT_MANAGER = "project_manager"
    PMO = "pmo"


class ResourceKind(StrEnum):
    HUMAN = "human"
    EQUIPMENT = "equipment"
    MATERIAL = "material"


class KnowledgeSource(StrEnum):
    PMBOK = "pmbok"
    LESSON_LEARNED = "lesson_learned"
    PROJECT_DOCUMENT = "project_document"
