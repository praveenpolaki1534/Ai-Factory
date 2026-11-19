import os


class Config(object):
    SECRET_KEY = os.environ.get('SECRET_KEY', 'aifp_test_dev_secret')
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL', 'sqlite:///library.db')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    LOAN_DAYS = int(os.getenv('LOAN_DAYS', '14'))


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite://'
