import os


class Config:
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Comma-separated networks every client must be able to reach; empty disables.
    REQUIRED_ALLOWED_NETS = os.environ.get("WG_REQUIRED_ALLOWED_NETS", "192.168.10.0/23")


class DevelopmentConfig(Config):
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///wg_configs.db"


class ProductionConfig(Config):
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///wg_configs.db")


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"


config = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
