from flask import Blueprint, jsonify, redirect, render_template, request, url_for
from flask_login import login_required, login_user, logout_user

from library.extensions import login_manager
from library.models import User

auth_bp = Blueprint('auth', __name__)


@login_manager.unauthorized_handler
def unauthorized():
    return jsonify(error='Login required'), 401


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = User.query.filter_by(email=request.form.get('email', '').lower()).first()
        if user is None or not user.check_password(request.form.get('password', '')):
            return render_template('auth/login.html', title='Log in', error='Wrong email or password'), 401
        login_user(user, remember=bool(request.form.get('remember')))
        return redirect(url_for('main.index'))
    return render_template('auth/login.html', title='Log in')


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('auth.login'))
