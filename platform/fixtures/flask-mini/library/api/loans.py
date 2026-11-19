from datetime import date, datetime, timedelta

from flask import abort, current_app, jsonify
from flask_login import current_user, login_required

from library.api import api_bp
from library.extensions import db
from library.models import Book, Loan


@api_bp.route('/books/<int:book_id>/loans', methods=['POST'])
@login_required
def borrow(book_id):
    book = Book.query.get_or_404(book_id)
    out = Loan.query.filter_by(book_id=book.id, returned_at=None).count()
    if out >= book.copies:
        return jsonify(error='No copies left'), 409
    loan = Loan(book_id=book.id, user_id=current_user.id,
                due_on=date.today() + timedelta(days=current_app.config['LOAN_DAYS']))
    db.session.add(loan)
    db.session.commit()
    return jsonify(loan.to_dict()), 201


@api_bp.route('/loans', methods=['GET'])
@login_required
def my_loans():
    loans = current_user.loans.order_by(Loan.borrowed_at.desc()).all()
    return jsonify([loan.to_dict() for loan in loans])


@api_bp.route('/loans/<int:loan_id>/return', methods=['POST'])
@login_required
def return_loan(loan_id):
    loan = Loan.query.get_or_404(loan_id)
    if loan.user_id != current_user.id:
        abort(403)
    if loan.returned_at is not None:
        return jsonify(error='Already returned'), 409
    loan.returned_at = datetime.utcnow()
    db.session.commit()
    return jsonify(loan.to_dict())
