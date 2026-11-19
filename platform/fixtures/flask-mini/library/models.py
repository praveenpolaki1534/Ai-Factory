from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from library.extensions import db, login_manager


class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    loans = db.relationship('Loan', backref='user', lazy='dynamic')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {'id': self.id, 'email': self.email, 'name': self.name, 'is_admin': self.is_admin}


class Book(db.Model):
    __tablename__ = 'books'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(120), nullable=False)
    isbn = db.Column(db.String(13), unique=True)
    copies = db.Column(db.Integer, nullable=False, default=1)
    price = db.Column(db.Numeric(8, 2))
    genre = db.Column(db.Enum('fiction', 'non_fiction', 'children', name='book_genre'))

    loans = db.relationship('Loan', backref='book', cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id, 'title': self.title, 'author': self.author, 'isbn': self.isbn,
            'copies': self.copies, 'price': str(self.price) if self.price is not None else None,
            'genre': self.genre,
        }


class Loan(db.Model):
    # No __tablename__: Flask-SQLAlchemy names the table "loan".
    id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.Integer, db.ForeignKey('books.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    borrowed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    due_on = db.Column(db.Date, nullable=False)
    returned_at = db.Column(db.DateTime)

    def to_dict(self):
        return {
            'id': self.id, 'book_id': self.book_id, 'user_id': self.user_id,
            'borrowed_at': self.borrowed_at.isoformat(), 'due_on': self.due_on.isoformat(),
            'returned_at': self.returned_at.isoformat() if self.returned_at else None,
        }


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))
