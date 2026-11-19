from flask import Flask, jsonify
from marshmallow import ValidationError

from config import Config
from library.extensions import db, login_manager, migrate


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)

    from library import models  # noqa: F401  (the tables, for Flask-Migrate)
    from library.api import api_bp
    from library.auth import auth_bp
    from library.main import main_bp
    from library.commands import send_reminders

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(api_bp)
    app.cli.add_command(send_reminders)

    @app.route('/health')
    def health():
        return jsonify(status='ok')

    @app.errorhandler(404)
    def not_found(error):
        return jsonify(error='Not found'), 404

    @app.errorhandler(403)
    def forbidden(error):
        return jsonify(error='Forbidden'), 403

    @app.errorhandler(ValidationError)
    def invalid(error):
        return jsonify(errors=error.messages), 422

    return app
