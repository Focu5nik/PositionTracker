class TrackerError(Exception):
    pass


class TrackerTimeout(TrackerError):
    pass


class TrackerConfigurationError(TrackerError):
    pass


class ProjectNotFound(TrackerError):
    pass


class ProjectAlreadyExists(TrackerError):
    pass


class ProjectVersionConflict(TrackerError):
    def __init__(self, current_version: int) -> None:
        super().__init__("Project version conflict")
        self.current_version = current_version


class InvalidProjectSettings(TrackerError):
    pass


class RunResourceNotFound(TrackerError):
    pass


class InvalidHistoryPagination(TrackerError):
    pass


class MissingCatalogProject(TrackerError):
    pass


class IdempotencyKeyConflict(TrackerError):
    pass
