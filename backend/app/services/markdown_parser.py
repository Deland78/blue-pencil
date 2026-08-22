"""
Markdown parser for user-written story concept content.

Parses structured Markdown into StoryConcept fields to enable user editing
in Markdown format while maintaining structured data for the AI agents.
"""
import re
from typing import Any, Dict, List, Optional


class ConceptMarkdownParser:
    """
    Parses user-written Markdown concept into structured fields.

    Expected format:
    ```markdown
    # Story Concept
    [main concept text]

    ## Story Arc
    ### Act 1
    [description]
    ### Act 2a
    [description]
    ### Act 2b
    [description]
    ### Act 3
    [description]

    ## Characters
    ### Character Name
    - **Role**: Role description
    - **Bio**: Biography text
    - **Goals**: Character goals
    - **Traits**: trait1, trait2, trait3

    ## World Building
    [world description]
    ### Core Rules
    - Rule 1
    - Rule 2
    ### Society and Culture
    [description]
    ### Power Structure
    [description]

    ## Core Concept
    ### Thematic Question
    [question]
    ### Core Promise
    [promise]
    ### Central Conflict
    [conflict]

    ## Plot
    ### Setup
    [description]
    ### Conflict
    [description]
    ### Climax
    [description]
    ### Resolution
    [description]

    ## Details
    - **Estimated Chapters**: 24

    ## Ending
    [ending description]
    ```
    """

    def parse(self, markdown: str) -> Dict[str, Any]:
        """
        Parse Markdown content into structured concept fields.

        Args:
            markdown: The Markdown text to parse

        Returns:
            Dictionary with structured concept fields
        """
        if not markdown or not markdown.strip():
            return {}

        result: Dict[str, Any] = {}

        # Extract main sections
        sections = self._split_sections(markdown)

        # Parse main concept (text after # Story Concept before first ##)
        result["concept"] = self._parse_concept_text(markdown)

        # Parse each major section
        if "Story Arc" in sections:
            result["story_arc"] = self._parse_story_arc(sections["Story Arc"])

        if "Characters" in sections:
            result["characters"] = self._parse_characters(sections["Characters"])

        if "World Building" in sections:
            result["world_building"] = self._parse_world_building(sections["World Building"])

        if "Core Concept" in sections:
            result["core_concept"] = self._parse_core_concept(sections["Core Concept"])

        if "Plot" in sections:
            result["plot"] = self._parse_plot(sections["Plot"])

        if "Details" in sections:
            chapter_count = self._parse_chapter_count(sections["Details"])
            if chapter_count:
                result["estimated_chapter_count"] = chapter_count

        if "Ending" in sections:
            result["ending_type"] = sections["Ending"].strip()

        return result

    def _split_sections(self, markdown: str) -> Dict[str, str]:
        """Split markdown into major sections by ## headers."""
        sections: Dict[str, str] = {}

        # Pattern to match ## headers (level 2)
        pattern = r'^##\s+(.+?)$'

        lines = markdown.split('\n')
        current_section: Optional[str] = None
        current_content: List[str] = []

        for line in lines:
            match = re.match(pattern, line, re.MULTILINE)
            if match:
                # Save previous section
                if current_section:
                    sections[current_section] = '\n'.join(current_content).strip()
                current_section = match.group(1).strip()
                current_content = []
            elif current_section:
                current_content.append(line)

        # Save last section
        if current_section:
            sections[current_section] = '\n'.join(current_content).strip()

        return sections

    def _parse_concept_text(self, markdown: str) -> str:
        """Extract main concept text after # Story Concept and before first ##."""
        # Find content after # Story Concept
        match = re.search(r'^#\s+Story Concept\s*\n(.*?)(?=^##|\Z)', markdown, re.MULTILINE | re.DOTALL)
        if match:
            return match.group(1).strip()

        # If no Story Concept header, return everything before first ##
        match = re.search(r'^(.*?)(?=^##|\Z)', markdown, re.MULTILINE | re.DOTALL)
        if match:
            # Remove any # header
            text = re.sub(r'^#\s+.*?\n', '', match.group(1))
            return text.strip()

        return ""

    def _parse_story_arc(self, content: str) -> Dict[str, str]:
        """Parse story arc into act components."""
        arc: Dict[str, str] = {}

        # Split by ### headers
        subsections = self._split_subsections(content)

        for name, text in subsections.items():
            # Normalize act names to snake_case
            key = self._normalize_key(name)
            arc[key] = text.strip()

        return arc

    def _parse_characters(self, content: str) -> List[Dict[str, Any]]:
        """Parse character definitions."""
        characters: List[Dict[str, Any]] = []

        # Split by ### headers (character names)
        subsections = self._split_subsections(content)

        for name, text in subsections.items():
            character = self._parse_single_character(name, text)
            if character:
                characters.append(character)

        return characters

    def _parse_single_character(self, name: str, content: str) -> Dict[str, Any]:
        """Parse a single character's details."""
        character: Dict[str, Any] = {"name": name}

        # Extract role
        role_match = re.search(r'\*\*Role\*\*:\s*(.+?)(?:\n|$)', content)
        if role_match:
            character["role"] = role_match.group(1).strip()

        # Extract bio
        bio_match = re.search(r'\*\*Bio\*\*:\s*(.+?)(?:\n|$)', content)
        if bio_match:
            character["bio"] = bio_match.group(1).strip()

        # Extract goals
        goals_match = re.search(r'\*\*Goals\*\*:\s*(.+?)(?:\n|$)', content)
        if goals_match:
            character["goals"] = goals_match.group(1).strip()

        # Extract traits (comma-separated)
        traits_match = re.search(r'\*\*Traits\*\*:\s*(.+?)(?:\n|$)', content)
        if traits_match:
            traits_text = traits_match.group(1).strip()
            # Split by comma and clean up
            character["key_traits"] = [t.strip() for t in traits_text.split(',') if t.strip()]

        return character

    def _parse_world_building(self, content: str) -> Dict[str, Any]:
        """Parse world building section."""
        result: Dict[str, Any] = {}

        # Get description (text before first ###)
        desc_match = re.search(r'^(.*?)(?=###|\Z)', content, re.DOTALL)
        if desc_match:
            result["description"] = desc_match.group(1).strip()

        # Parse subsections
        subsections = self._split_subsections(content)

        if "Core Rules" in subsections:
            result["core_rules"] = self._parse_bullet_list(subsections["Core Rules"])

        for name in ["Society and Culture", "Power Structure"]:
            if name in subsections:
                key = self._normalize_key(name)
                result[key] = subsections[name].strip()

        return result

    def _parse_core_concept(self, content: str) -> Dict[str, str]:
        """Parse core concept elements."""
        result: Dict[str, str] = {}

        subsections = self._split_subsections(content)

        for name, text in subsections.items():
            key = self._normalize_key(name)
            result[key] = text.strip()

        return result

    def _parse_plot(self, content: str) -> Dict[str, str]:
        """Parse plot structure."""
        result: Dict[str, str] = {}

        subsections = self._split_subsections(content)

        for name, text in subsections.items():
            key = self._normalize_key(name)
            result[key] = text.strip()

        return result

    def _parse_chapter_count(self, content: str) -> Optional[int]:
        """Extract estimated chapter count from details section."""
        match = re.search(r'\*\*Estimated Chapters\*\*:\s*(\d+)', content)
        if match:
            return int(match.group(1))
        return None

    def _split_subsections(self, content: str) -> Dict[str, str]:
        """Split content into subsections by ### or #### headers."""
        sections: Dict[str, str] = {}

        # Pattern to match ### or #### headers
        pattern = r'^#{3,4}\s+(.+?)$'

        lines = content.split('\n')
        current_section: Optional[str] = None
        current_content: List[str] = []

        for line in lines:
            match = re.match(pattern, line)
            if match:
                # Save previous section
                if current_section:
                    sections[current_section] = '\n'.join(current_content).strip()
                current_section = match.group(1).strip()
                current_content = []
            elif current_section:
                current_content.append(line)

        # Save last section
        if current_section:
            sections[current_section] = '\n'.join(current_content).strip()

        return sections

    def _parse_bullet_list(self, content: str) -> List[str]:
        """Parse bullet list items."""
        items: List[str] = []

        for line in content.split('\n'):
            line = line.strip()
            if line.startswith('-') or line.startswith('*'):
                # Remove bullet and clean up
                item = re.sub(r'^[-*]\s*', '', line).strip()
                if item:
                    items.append(item)

        return items

    @staticmethod
    def _normalize_key(name: str) -> str:
        """Convert section name to snake_case key."""
        # Handle common patterns
        key = name.lower()
        # Replace spaces with underscores
        key = re.sub(r'\s+', '_', key)
        # Remove non-alphanumeric except underscores
        key = re.sub(r'[^a-z0-9_]', '', key)
        return key
