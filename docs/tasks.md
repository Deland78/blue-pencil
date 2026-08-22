# Tasks Reference

Tasks in this system are dynamically created by Agent classes.

## Story Writer Tasks

### Character Profiles
*   **Method**: `create_character_profile_task(project_description, genre)`
*   **Input**: Project concept and genre.
*   **Output**: JSON list of 3 character profiles.
*   **Dependencies**: None.

### World Building
*   **Method**: `create_world_building_task(project_description, genre)`
*   **Input**: Project concept and genre.
*   **Output**: Detailed world description (locations, rules).
*   **Dependencies**: None.

### Write Chapter
*   **Method**: `create_chapter_task(chapter_idea, story_context)`
*   **Input**: Specific idea for the chapter and overall story context.
*   **Output**: 1000+ words of narrative prose.
*   **Dependencies**: Should ideally follow an outline (not enforced by code).

## Outline Tasks

### Chapter Outline
*   **Method**: `create_chapter_outline_task(chapter_title, story_context)`
*   **Input**: Chapter title and context.
*   **Output**: Structured outline/beat-sheet.

## Editor Tasks

### Review Draft
*   **Method**: `review_draft_task(draft_text, target_audience)`
*   **Input**: Raw text and audience demographic.
*   **Output**: Critique with 3-5 suggestions.

### Check Continuity
*   **Method**: `check_continuity_task(current_text, story_bible)`
*   **Input**: Text to check and the "truth" source (story bible).
*   **Output**: List of errors or "No issues found".
