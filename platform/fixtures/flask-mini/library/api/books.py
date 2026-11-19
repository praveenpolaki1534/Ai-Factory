from flask import jsonify, request
from flask_login import login_required

from library.api import api_bp
from library.decorators import admin_required
from library.extensions import db
from library.models import Book
from library.schemas import book_schema


@api_bp.route('/books', methods=['GET'])
def list_books():
    books = Book.query.order_by(Book.title).all()
    return jsonify([book.to_dict() for book in books])


@api_bp.route('/books/<int:book_id>', methods=['GET'])
def get_book(book_id):
    book = Book.query.get_or_404(book_id)
    return jsonify(book.to_dict())


@api_bp.route('/books', methods=['POST'])
@login_required
@admin_required
def create_book():
    data = book_schema.load(request.get_json() or {})
    book = Book(**data)
    db.session.add(book)
    db.session.commit()
    return jsonify(book.to_dict()), 201


@api_bp.route('/books/<int:book_id>', methods=['PUT'])
@login_required
@admin_required
def update_book(book_id):
    book = Book.query.get_or_404(book_id)
    data = book_schema.load(request.get_json() or {}, partial=True)
    for key, value in data.items():
        setattr(book, key, value)
    db.session.commit()
    return jsonify(book.to_dict())


@api_bp.route('/books/<int:book_id>', methods=['DELETE'])
@login_required
@admin_required
def delete_book(book_id):
    book = Book.query.get_or_404(book_id)
    db.session.delete(book)
    db.session.commit()
    return '', 204
