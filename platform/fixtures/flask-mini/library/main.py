from flask import Blueprint, render_template

from library.models import Book

main_bp = Blueprint('main', __name__)


@main_bp.route('/')
def index():
    books = Book.query.order_by(Book.title).all()
    return render_template('index.html', title='Library', books=books)
