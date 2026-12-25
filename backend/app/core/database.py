from fastapi import HTTPException
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure
from app.core.config import settings
from app.core.indexes import ensure_indexes
import logging

logger = logging.getLogger(__name__)

class Database:
    client: MongoClient = None
    db = None

    def connect(self):
        self._connect_mongo()

    def _connect_mongo(self):
        try:
            if settings.MONGO_URI:
                self.client = MongoClient(
                    settings.MONGO_URI,
                    serverSelectionTimeoutMS=5000,
                )
                self.db = self.client[settings.DB_NAME]
                self.client.admin.command('ping')
                logger.info("Successfully connected to MongoDB")
                ensure_indexes(self.db)
            else:
                logger.warning("MONGO_URI not set. MongoDB connection skipped.")
        except ConnectionFailure as e:
            logger.error(f"Could not connect to MongoDB: {e}")
            self.client = None
            self.db = None
        except Exception as e:
            logger.error(f"Error initializing MongoDB: {e}")
            self.client = None
            self.db = None

    def ensure_connected(self):
        """Check MongoDB is connected; attempt reconnect if not."""
        if self.db is not None:
            try:
                self.client.admin.command('ping')
                return
            except Exception:
                logger.warning("MongoDB ping failed, reconnecting...")
                self.client = None
                self.db = None
        self._connect_mongo()
        if self.db is None:
            raise HTTPException(status_code=503, detail="Database unavailable")

    def close(self):
        if self.client:
            self.client.close()
            logger.info("MongoDB connection closed")

db = Database()
