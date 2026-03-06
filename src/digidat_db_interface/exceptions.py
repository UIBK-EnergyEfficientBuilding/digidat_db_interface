class DigidatError(Exception):
    """
    Base exception for the digidat_db_interface package.

    All custom exceptions in this package should inherit from DigidatError.
    """


class ConnectionError(DigidatError):
    """
    Error raised when the database connection cannot be established or closed properly.
    """

    ...


class QueryError(DigidatError):
    """
    Error raised when an SQL query fails or returns unexpected results.
    """

    ...


class ValidationError(DigidatError):
    """
    Error raised when input parameters to functions are invalid.
    """

    ...
