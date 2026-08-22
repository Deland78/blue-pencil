from fastapi import HTTPException
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure
from app.core.config import settings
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
                # Index creation is best-effort; don't kill the connection if it fails
                try:
                    self.db.projects.create_index([("owner_id", 1)])
                    self.db.users.create_index([("email", 1)], unique=True)
                    self.db.users.create_index([("username", 1)], unique=True)
                    # Calibration indexes
                    self.db.calibration_examples.create_index(
                        [("dimension", 1), ("score", 1), ("genre", 1)]
                    )
                    self.db.calibration_examples.create_index([("provenance.project_id", 1)])
                    self.db.calibration_examples.create_index([("provenance.source_type", 1)])
                    self.db.editorial_rules.create_index(
                        [("scope.level", 1), ("dimension", 1), ("active", 1)]
                    )
                    self.db.editorial_rules.create_index([("scope.genre", 1)])
                    self.db.editorial_rules.create_index(
                        [("scope.project_id", 1), ("scope.chapter_number", 1)]
                    )
                    # Manuscript document + version indexes (Phase 1)
                    self.db.documents.create_index(
                        [("project_id", 1), ("kind", 1)], unique=True
                    )
                    # unique (document_id, number) is the backstop for
                    # version-number integrity (see document_service._next_number)
                    self.db.doc_versions.create_index(
                        [("document_id", 1), ("number", 1)], unique=True
                    )
                    self.db.doc_versions.create_index(
                        [("project_id", 1), ("created_at", 1)]
                    )
                    # Review + issue indexes (Phase 2)
                    self.db.reviews.create_index([("project_id", 1), ("created_at", 1)])
                    self.db.review_issues.create_index([("review_id", 1), ("state", 1)])
                    self.db.review_issues.create_index([("project_id", 1), ("state", 1)])
                    # Canon fact indexes (Phase 3) — facts are keyed by the
                    # model's "id" field (not Mongo's _id), so it gets a
                    # unique index (also kills the id-lookup collection scans)
                    self.db.canon_facts.create_index("id", unique=True)
                    self.db.canon_facts.create_index([("project_id", 1), ("status", 1)])
                    self.db.canon_facts.create_index([("project_id", 1), ("entity_slug", 1)])
                    self.db.canon_facts.create_index(
                        [("project_id", 1), ("entity_type", 1), ("status", 1)]
                    )
                    self.db.canon_facts.create_index([("project_id", 1), ("created_at", 1)])
                    # Lookback misses indexes
                    self.db.lookback_misses.create_index(
                        [("reflected", 1), ("created_at", 1)]
                    )
                    self.db.lookback_misses.create_index([("project_id", 1)])
                    self.db.lookback_misses.create_index([("category", 1)])
                    # Voice anchor indexes (Phase 5)
                    self.db.voice_anchors.create_index("id", unique=True)
                    self.db.voice_anchors.create_index(
                        [("project_id", 1), ("status", 1)]
                    )
                    self.db.voice_anchors.create_index(
                        [("project_id", 1), ("order", 1)]
                    )

                    # Studio Ledger UI (Phase 5): filtered, newest-first reads.
                    self.db.ledger_entries.create_index([("ts", -1)])
                    self.db.ledger_entries.create_index([("workflow", 1), ("ts", -1)])
                    self.db.ledger_entries.create_index([("project_id", 1), ("ts", -1)])
                    # Server-side sort (GW3.2 F10): the Ledger list sorts the FULL
                    # filtered set by cost/input/output. Without these an unindexed
                    # find().sort() over multi-KB prompt/output blobs hits Mongo's
                    # 32MB in-memory sort ceiling as the ledger grows. Mirror the
                    # _SORT_FIELDS whitelist; the ts-desc tail matches the query's
                    # stable tiebreak.
                    self.db.ledger_entries.create_index([("cost_usd", -1), ("ts", -1)])
                    self.db.ledger_entries.create_index([("input_tokens", -1), ("ts", -1)])
                    self.db.ledger_entries.create_index([("output_tokens", -1), ("ts", -1)])
                except Exception as idx_err:
                    logger.warning(f"Index creation failed (non-fatal): {idx_err}")

                # Desk transcript unique index (GW3 Phase 1 "The Desk"): the
                # unique (project_id, seq) index backstops the atomic table_meta
                # seq counter — a colliding seq fails on duplicate key (the
                # service re-allocates and retries) instead of two turns sharing
                # a seq. It gets its OWN try/except so an earlier create_index
                # failure in the shared block above can never skip registering
                # THIS safety-critical index (integrity guarantee, not just a
                # read-speed hint).
                try:
                    self.db.table_turns.create_index(
                        [("project_id", 1), ("seq", 1)], unique=True
                    )
                except Exception as idx_err:
                    logger.warning(
                        f"table_turns unique index creation failed (non-fatal): {idx_err}"
                    )

                # Riff pitches envelope (GW3 Phase 4, Group A): the validated pitch
                # set for a segment is persisted ONCE under a unique
                # (project_id, root_seq, segment) key, so a crash mid fan-out heals
                # from it on retry without re-billing the distill call.
                try:
                    self.db.table_riff_envelopes.create_index(
                        [("project_id", 1), ("root_seq", 1), ("segment", 1)],
                        unique=True,
                    )
                except Exception as idx_err:
                    logger.warning(
                        f"table_riff_envelopes index creation failed (non-fatal): {idx_err}"
                    )

                # One active exclusive job per (project_id, type) (GW3 Phase 4,
                # Group C5): a partial UNIQUE index over rows flagged active:true is
                # the ONLY atomic backstop against two concurrent same-type jobs
                # (e.g. a double-clicked riff) — check-then-act guards have a TOCTOU
                # window this closes.
                try:
                    self.db.jobs.create_index(
                        [("project_id", 1), ("type", 1)], unique=True,
                        partialFilterExpression={"active": True},
                        name="one_active_job_per_project_type",
                    )
                except Exception as idx_err:
                    logger.warning(
                        f"jobs active-unique index creation failed (non-fatal): {idx_err}"
                    )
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
