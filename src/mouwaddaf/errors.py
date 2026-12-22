"""Exception types shared across mouwaddaf."""


class MouwaddafError(Exception):
    """A user-facing error: printed without a traceback, exit code 1."""


class ConfigError(MouwaddafError):
    pass


class PlanError(MouwaddafError):
    """The plan (from the agent or on disk) is not valid."""


class BackendError(MouwaddafError):
    """The agent backend failed, timed out or returned something unusable."""


class GitError(MouwaddafError):
    pass
