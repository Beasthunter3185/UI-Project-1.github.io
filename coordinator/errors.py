"""Exceptions the API turns into HTTP status codes (see main.create_app)."""


class LeaseError(Exception):
    """A request that conflicts with current state (HTTP 409)."""


class NotFound(Exception):
    """An unknown node, task, run or artifact (HTTP 404)."""
