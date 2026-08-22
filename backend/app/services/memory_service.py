"""
MongoDB registry service for story-bible continuity data.

Provides the persisted continuity registries consumed by
``context_assembly``, ``contract_service``, and ``retrospective_service``:
foreshadowing threads, entity states, character moments, and rolling
chapter summaries. All storage is MongoDB — there is no external vector
store or semantic-recall dependency.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.database import db

logger = logging.getLogger(__name__)


class MemoryService:
    """Manages story-bible continuity registries in MongoDB."""

    # -------------------------------------------------------------------
    # Foreshadowing Registry
    # -------------------------------------------------------------------

    def add_foreshadowing(
        self,
        project_id: str,
        element: str,
        chapter_planted: int,
        intended_resolution: str,
        protection_notes: str = "",
    ) -> Any:
        """
        Record a foreshadowing element planted in the story.

        Returns:
            The inserted document's _id
        """
        doc = {
            "project_id": project_id,
            "element": element,
            "chapter_planted": chapter_planted,
            "intended_resolution": intended_resolution,
            "protection_notes": protection_notes,
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        result = db.db.foreshadowing.insert_one(doc)
        logger.info(f"Added foreshadowing element for project {project_id}: {element[:50]}")
        return result.inserted_id

    def get_foreshadowing_registry(self, project_id: str) -> List[Dict[str, Any]]:
        """
        Get all open foreshadowing elements for a project.

        Returns:
            List of foreshadowing documents with status "open"
        """
        return list(db.db.foreshadowing.find(
            {"project_id": project_id, "status": "open"}
        ))

    def resolve_foreshadowing(
        self,
        project_id: str,
        item_id: str,
        chapter_resolved: int,
    ) -> None:
        """
        Mark a foreshadowing element as resolved.
        """
        db.db.foreshadowing.update_one(
            {"_id": item_id, "project_id": project_id},
            {"$set": {
                "status": "resolved",
                "chapter_resolved": chapter_resolved,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }},
        )
        logger.info(f"Resolved foreshadowing {item_id} in chapter {chapter_resolved}")

    # -------------------------------------------------------------------
    # Entity Registry
    # -------------------------------------------------------------------

    def update_entity(
        self,
        project_id: str,
        entity_name: str,
        fields: Dict[str, Any],
    ) -> None:
        """
        Upsert an entity in the registry with field updates.
        """
        update_fields = {**fields}
        update_fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        db.db.entity_registry.update_one(
            {"project_id": project_id, "entity_name": entity_name},
            {"$set": update_fields},
            upsert=True,
        )
        logger.info(f"Updated entity '{entity_name}' for project {project_id}")

    def get_entity_registry(self, project_id: str) -> List[Dict[str, Any]]:
        """
        Get all entities for a project.

        Returns:
            List of entity documents
        """
        return list(db.db.entity_registry.find(
            {"project_id": project_id}
        ))

    # -------------------------------------------------------------------
    # Character Moments
    # -------------------------------------------------------------------

    def record_character_moment(
        self,
        project_id: str,
        character: str,
        chapter: int,
        moment_type: str,
        description: str,
    ) -> Any:
        """
        Record a significant character moment.

        Returns:
            The inserted document's _id
        """
        doc = {
            "project_id": project_id,
            "character": character,
            "chapter": chapter,
            "moment_type": moment_type,
            "description": description,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        result = db.db.character_moments.insert_one(doc)
        logger.info(f"Recorded character moment for {character} in chapter {chapter}")
        return result.inserted_id

    def get_character_moments(
        self,
        project_id: str,
        chapter_min: Optional[int] = None,
        chapter_max: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Query character moments for a project, optionally filtered by chapter range.

        Returns:
            List of character moment documents
        """
        query: Dict[str, Any] = {"project_id": project_id}
        if chapter_min is not None or chapter_max is not None:
            chapter_filter: Dict[str, int] = {}
            if chapter_min is not None:
                chapter_filter["$gte"] = chapter_min
            if chapter_max is not None:
                chapter_filter["$lte"] = chapter_max
            query["chapter"] = chapter_filter
        return list(db.db.character_moments.find(query))

    # -------------------------------------------------------------------
    # Rolling Summary
    # -------------------------------------------------------------------

    def update_rolling_summary(
        self,
        project_id: str,
        chapter_number: int,
        full_summary: str,
    ) -> None:
        """
        Upsert a chapter's rolling summary.
        """
        db.db.rolling_summaries.update_one(
            {"project_id": project_id, "chapter_number": chapter_number},
            {"$set": {
                "full_summary": full_summary,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }},
            upsert=True,
        )
        logger.info(f"Updated rolling summary for project {project_id} chapter {chapter_number}")

    def get_rolling_summary(
        self,
        project_id: str,
        current_chapter: int,
    ) -> str:
        """
        Get a tiered rolling summary for a project.

        Implements tiered compression based on distance from current chapter:
        - Within 2 chapters: full text
        - Within 5 chapters: first 300 characters
        - Older: first 100 characters

        Returns:
            Formatted string with tiered chapter summaries, sorted by chapter number
        """
        summaries = list(db.db.rolling_summaries.find(
            {"project_id": project_id}
        ))

        if not summaries:
            return ""

        # Sort by chapter number
        summaries.sort(key=lambda s: s.get("chapter_number", 0))

        lines = []
        for s in summaries:
            ch_num = s.get("chapter_number", 0)
            full_text = s.get("full_summary", "")
            distance = abs(current_chapter - ch_num)

            if distance <= 2:
                # Recent: full detail
                text = full_text
            elif distance <= 5:
                # Mid-range: first 300 chars
                text = full_text[:300]
                if len(full_text) > 300:
                    text += "..."
            else:
                # Old: first 100 chars
                text = full_text[:100]
                if len(full_text) > 100:
                    text += "..."

            lines.append(f"Chapter {ch_num}: {text}")

        return "\n".join(lines)


# Singleton instance
memory_service = MemoryService()
