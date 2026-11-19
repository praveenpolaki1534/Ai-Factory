from flask import Blueprint

api_bp = Blueprint('api', __name__, url_prefix='/api')

# The routes register themselves on api_bp when imported.
from library.api import books, loans, users  # noqa: E402,F401
