from marshmallow import Schema, fields, validate


class BookSchema(Schema):
    id = fields.Int(dump_only=True)
    title = fields.Str(required=True, validate=validate.Length(min=1, max=200))
    author = fields.Str(required=True, validate=validate.Length(min=1, max=120))
    isbn = fields.Str(validate=validate.Length(equal=13))
    copies = fields.Int(validate=validate.Range(min=0, max=100))
    price = fields.Decimal(places=2, allow_none=True)
    genre = fields.Str(validate=validate.OneOf(['fiction', 'non_fiction', 'children']))


class UserSchema(Schema):
    email = fields.Email(required=True)
    name = fields.Str(required=True, validate=validate.Length(min=1, max=80))
    password = fields.Str(required=True, load_only=True, validate=validate.Length(min=8))


book_schema = BookSchema()
user_schema = UserSchema()
