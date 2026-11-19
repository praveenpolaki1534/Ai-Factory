from flask import jsonify, request

from library.api import api_bp
from library.extensions import db
from library.models import User
from library.schemas import user_schema


@api_bp.route('/users', methods=['POST'])
def register():
    data = user_schema.load(request.get_json() or {})
    if User.query.filter_by(email=data['email'].lower()).first() is not None:
        return jsonify(error='Email already registered'), 409
    user = User(email=data['email'].lower(), name=data['name'])
    user.set_password(data['password'])
    db.session.add(user)
    db.session.commit()
    return jsonify(user.to_dict()), 201
