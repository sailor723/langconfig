# Copyright (c) 2025 Cade Russell (Ghost Peony)
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""
Skill Registry - In-memory registry with database persistence.

Responsible for:
- Maintaining indexed skills in memory for fast lookup
- Syncing with database on changes
- Providing query APIs (by ID, by tags, semantic search)
- Managing skill lifecycle (load, reload, invalidate)
"""

import asyncio
import logging
from pathlib import Path
from typing import Dict, List, Optional, Set
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.skill import Skill, SkillExecution, SkillSourceType, SkillInvocationType
from core.skills.loader import SkillLoader, ParsedSkill, SkillDiscoveryResult
from db.database import get_async_session, AsyncSessionLocal

logger = logging.getLogger(__name__)




def _personal_dir_for_current_user():
    """`backend/skills/personal/<user id>` for whoever is asking, else the parent.

    Kept here rather than inline so creation and discovery cannot drift apart: both now
    answer "where do this account's skills live?" from the same resolver.
    """
    from services import user_roots

    return user_roots.personal_skills_dir_for(user_roots.subject_user_id())



class SkillRegistry:
    """
    Central registry for skills with in-memory caching.

    Provides fast in-memory lookups while persisting to database.
    Automatically syncs skills from filesystem on initialization.

    Usage:
        registry = SkillRegistry()
        await registry.initialize()

        skill = registry.get_skill("python-testing")
        matching = registry.find_by_tags(["python", "testing"])
    """

    _instance: Optional['SkillRegistry'] = None

    def __init__(self):
        self._skills: Dict[str, Skill] = {}  # skill_id -> Skill
        self._by_tag: Dict[str, Set[str]] = {}  # tag -> set of skill_ids
        self._loader = SkillLoader()
        self._initialized = False
        self._lock = asyncio.Lock()

    @classmethod
    def get_instance(cls) -> 'SkillRegistry':
        """Get singleton registry instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls):
        """Reset singleton (useful for testing)."""
        cls._instance = None

    async def initialize(self, project_paths: Optional[List[str]] = None) -> int:
        """
        Initialize registry by scanning filesystem and syncing with database.

        Args:
            project_paths: Optional list of project paths to scan for skills

        Returns:
            Number of skills loaded
        """
        async with self._lock:
            if self._initialized:
                return len(self._skills)

            logger.info("Initializing skill registry...")

            # Update loader with project paths
            if project_paths:
                self._loader.project_paths = project_paths

            # Discover all skills from filesystem
            discovered = self._loader.discover_all()

            # Load and index each skill
            loaded_count = 0
            async with AsyncSessionLocal() as session:
                for discovery in discovered:
                    success = await self._load_and_index_skill(
                        session,
                        discovery.skill_path,
                        discovery.source_type,
                        discovery.project_path,
                        getattr(discovery, "owner_id", None),
                    )
                    if success:
                        loaded_count += 1
                await session.commit()

            # Prune after indexing, not only on `reload-all`. The index is additive by
            # construction — it upserts every SKILL.md it finds and never asks whether a row it did
            # not find still deserves to exist — so a rename leaves the old id behind with a dead
            # `source_path`, and nothing removes it until someone happens to POST
            # /api/skills/reload-all. Measured (2026-12-11, ECS): a directory move during an upgrade
            # stranded ten rows for a month; the Skills page listed each renamed skill twice, the
            # ghosts carried pre-rename bodies, and an agent prompt still named one of them.
            # Startup is the moment we already know the filesystem, so make it the moment the table
            # agrees with it.
            await self.prune_deleted()

            self._initialized = True
            logger.info(f"Skill registry initialized with {loaded_count} skills")
            return loaded_count

    async def _load_and_index_skill(
        self,
        session: AsyncSession,
        skill_dir: str,
        source_type: str,
        project_path: Optional[str],
        owner_id: Optional[int] = None,
    ) -> bool:
        """
        Load a skill from filesystem and sync to database.

        Returns True if skill was successfully loaded.
        """
        parsed = self._loader.load_skill(skill_dir)
        if not parsed:
            logger.error(f"Failed to parse skill from {skill_dir}")
            return False

        logger.info(f"Parsed skill '{parsed.skill_id}' from {skill_dir}")

        try:
            # Check if skill exists in database. Keyed by (skill_id, owner) for personal
            # skills: two accounts may legitimately hold a skill with the same id, and a
            # lookup by id alone would let one account's file overwrite the other's row.
            query = select(Skill).where(Skill.skill_id == parsed.skill_id)
            if owner_id is None:
                query = query.where(Skill.owner_id.is_(None))
            else:
                query = query.where(Skill.owner_id == owner_id)
            result = await session.execute(query)
            existing_skill = result.scalar_one_or_none()

            if existing_skill is None and owner_id is not None:
                # Legacy rows were written by the startup FS→DB sync with
                # owner_id NULL (it did not parse `personal/<uid>/`), while the
                # unique index is on skill_id alone. Looking up (id, owner) then
                # inserting therefore hit ix_skills_skill_id and rolled back the
                # whole session — `skill()` failed for EVERY skill, not just the
                # one colliding (measured 2026-11-01, 'social-media').
                # Adopt the orphan row and stamp the owner on it.
                legacy = await session.execute(
                    select(Skill).where(Skill.skill_id == parsed.skill_id, Skill.owner_id.is_(None))
                )
                existing_skill = legacy.scalar_one_or_none()
                if existing_skill is not None:
                    existing_skill.owner_id = owner_id
                    logger.info(f"Adopted legacy skill '{parsed.skill_id}' for owner {owner_id}")

            if existing_skill:
                # `source_path` is where the skill IS, not what it says — keep it true even when the
                # content has not changed. Gating it on mtime is how a moved install ends up with
                # rows pointing at a directory that no longer exists: `cp -a` preserves mtimes, so
                # the file never looks newer, and 104 of 130 rows kept a dead `/root/langconfig.new`
                # prefix through an upgrade until the next content edit (measured 2026-12-11, ECS).
                # The skill still ran; "show me its files" and the editor's tree did not.
                if (existing_skill.source_path or "").strip() != (parsed.source_path or "").strip():
                    logger.info(
                        f"Repointing skill '{parsed.skill_id}': {existing_skill.source_path} -> {parsed.source_path}"
                    )
                    existing_skill.source_path = parsed.source_path
                    existing_skill.indexed_at = datetime.utcnow()

                # Update if file changed
                if existing_skill.file_modified_at < parsed.file_modified_at:
                    existing_skill.name = parsed.name
                    existing_skill.description = parsed.description
                    existing_skill.version = parsed.version
                    existing_skill.author = parsed.author
                    existing_skill.tags = parsed.tags
                    existing_skill.triggers = parsed.triggers
                    existing_skill.allowed_tools = parsed.allowed_tools
                    existing_skill.required_context = parsed.required_context
                    existing_skill.instructions = parsed.instructions
                    existing_skill.examples = parsed.examples
                    existing_skill.file_modified_at = parsed.file_modified_at
                    existing_skill.indexed_at = datetime.utcnow()
                    logger.debug(f"Updated skill '{parsed.skill_id}' from filesystem")
                skill = existing_skill
            else:
                # Create new skill record
                skill = Skill(
                    skill_id=parsed.skill_id,
                    name=parsed.name,
                    description=parsed.description,
                    version=parsed.version,
                    author=parsed.author,
                    source_type=SkillSourceType(source_type),
                    source_path=parsed.source_path,
                    tags=parsed.tags,
                    triggers=parsed.triggers,
                    allowed_tools=parsed.allowed_tools,
                    required_context=parsed.required_context,
                    instructions=parsed.instructions,
                    examples=parsed.examples,
                    file_modified_at=parsed.file_modified_at
                )
                session.add(skill)
                logger.debug(f"Created new skill '{parsed.skill_id}'")

            # Index in memory
            self._skills[parsed.skill_id] = skill

            # Build tag index
            for tag in parsed.tags:
                tag_lower = tag.lower()
                if tag_lower not in self._by_tag:
                    self._by_tag[tag_lower] = set()
                self._by_tag[tag_lower].add(parsed.skill_id)

            return True

        except Exception as e:
            import traceback
            logger.error(f"Failed to index skill '{parsed.skill_id}': {e}")
            logger.error(traceback.format_exc())
            return False

    def get_skill(self, skill_id: str) -> Optional[Skill]:
        """Get skill by ID."""
        return self._skills.get(skill_id)

    def list_all(self) -> List[Skill]:
        """List all registered skills."""
        return list(self._skills.values())

    def search(self, query: str) -> List[Skill]:
        """
        Simple text search across skill names and descriptions.

        For semantic search, use SkillMatcher instead.
        """
        query_lower = query.lower()
        results = []
        for skill in self._skills.values():
            if (query_lower in skill.name.lower() or
                query_lower in skill.description.lower() or
                query_lower in skill.skill_id.lower()):
                results.append(skill)
        return results

    async def reload_skill(self, skill_id: str) -> bool:
        """
        Reload a single skill from filesystem.

        Returns True if skill was successfully reloaded.
        """
        skill = self._skills.get(skill_id)
        if not skill:
            logger.warning(f"Cannot reload unknown skill '{skill_id}'")
            return False

        async with self._lock:
            async with AsyncSessionLocal() as session:
                # Remove from tag index
                for tag in skill.tags:
                    tag_lower = tag.lower()
                    if tag_lower in self._by_tag:
                        self._by_tag[tag_lower].discard(skill_id)

                # Reload
                success = await self._load_and_index_skill(
                    session,
                    skill.source_path,
                    skill.source_type.value,
                    None  # project_path not tracked on reload
                )
                await session.commit()
                return success

    async def reload_all(self, project_paths: Optional[List[str]] = None) -> int:
        """
        Reload all skills from filesystem.

        Returns number of skills loaded.
        """
        async with self._lock:
            # Clear in-memory state
            self._skills.clear()
            self._by_tag.clear()
            self._initialized = False

        # Re-initialize
        count = await self.initialize(project_paths)
        await self.prune_deleted()
        return count

    async def prune_deleted(self) -> List[str]:
        """Delete the rows of builtin skills the filesystem no longer offers.

        Measured (2026-11-13): `backend/skills/builtin/db-query/` was renamed to `db-sql-query`, and
        after `POST /api/skills/reload-all` the library listed 116 skills — including the one that
        no longer existed on disk. Nothing failed: the agent list still offered it, and any attempt
        to read its SKILL.md was a 404. A skill that cannot be read is not a skill, and a stale row
        is how a renamed skill becomes two half-skills (the new one unbound, the old one unreadable).

        Keyed on the **id against a fresh scan**, not on `source_path` existence. The path check
        reads as the obvious rule and is a trap: measured (2026-12-11, ECS), an upgrade copied the
        install to `/root/langconfig.new` and then moved it to `/root/langconfig`. `cp -a` keeps
        mtimes, and `_load_and_index_skill` only rewrites a row when the file is newer, so 104 of
        130 rows kept the dead prefix while their skills sat on disk. Pruning by path would have
        deleted 104 live skills in one call; what is dead is the id, never the prefix. A stale
        `source_path` on a live skill is repaired by the indexer, not deleted here.

        Personal skills live in the database and are untouched: only rows claiming `builtin` whose
        id the builtin scan cannot find are removed.
        """
        try:
            # The id is the directory basename, exactly as `SkillLoader.load_skill` derives it:
            # `SkillDiscoveryResult` carries `skill_path` and no id, so deriving it any other way
            # would compare rows against a key the loader never uses.
            on_disk = {Path(d.skill_path).name for d in self._loader.discover_all()}
        except Exception as exc:  # noqa: BLE001 — a broken scan must not empty the catalogue
            logger.warning(f"Skipping skill prune: filesystem scan failed ({exc})")
            return []

        removed: List[str] = []
        async with AsyncSessionLocal() as session:
            rows = (await session.execute(select(Skill))).scalars().all()
            for skill in rows:
                if skill.source_type != SkillSourceType.BUILTIN:
                    continue
                if skill.skill_id in on_disk:
                    continue
                await session.delete(skill)
                removed.append(skill.skill_id)
                self._skills.pop(skill.skill_id, None)
            if removed:
                await session.commit()
                logger.info(f"Pruned {len(removed)} skill row(s) whose skill is gone from disk: {removed}")
        return removed

    async def update_skill(self, skill: Skill) -> bool:
        """
        Update a skill's data in the database.

        Args:
            skill: The skill object with updated fields

        Returns:
            True if successfully updated
        """
        async with AsyncSessionLocal() as session:
            try:
                result = await session.execute(
                    select(Skill).where(Skill.skill_id == skill.skill_id)
                )
                db_skill = result.scalar_one_or_none()

                if not db_skill:
                    logger.warning(f"Cannot update unknown skill '{skill.skill_id}'")
                    return False

                # Update fields — copy ALL editable fields from the new skill
                # so the UI's per-section saves actually persist.
                db_skill.name = skill.name
                db_skill.description = skill.description
                db_skill.tags = skill.tags
                db_skill.triggers = skill.triggers
                db_skill.instructions = skill.instructions
                db_skill.allowed_tools = skill.allowed_tools
                db_skill.examples = skill.examples
                db_skill.author = skill.author
                db_skill.version = skill.version
                db_skill.required_context = skill.required_context
                db_skill.updated_at = skill.updated_at

                await session.commit()
                await session.refresh(db_skill)

                # Update in-memory cache with the refreshed DB row (so the
                # returned object reflects committed values, not the stale input).
                self._skills[skill.skill_id] = db_skill
                logger.info(f"Updated skill '{skill.skill_id}'")
                return True

            except Exception as e:
                logger.error(f"Failed to update skill '{skill.skill_id}': {e}")
                await session.rollback()
                return False

    async def delete_skill(self, skill_id: str) -> bool:
        """
        Delete a skill from the database and in-memory cache.

        Args:
            skill_id: The skill ID to delete

        Returns:
            True if successfully deleted
        """
        from models.skill import Skill as SkillModel

        async with AsyncSessionLocal() as session:
            try:
                # Find the skill in database
                result = await session.execute(
                    select(SkillModel).where(SkillModel.skill_id == skill_id)
                )
                db_skill = result.scalar_one_or_none()

                if not db_skill:
                    logger.warning(f"Skill '{skill_id}' not found in database")
                    # Still remove from memory if present
                    if skill_id in self._skills:
                        del self._skills[skill_id]
                    return True

                # Delete from database
                await session.delete(db_skill)
                await session.commit()

                # Remove from in-memory cache
                if skill_id in self._skills:
                    del self._skills[skill_id]

                logger.info(f"Deleted skill '{skill_id}'")
                return True

            except Exception as e:
                logger.error(f"Failed to delete skill '{skill_id}': {e}")
                await session.rollback()
                return False

    async def create_skill(
        self,
        skill_id: str,
        name: str,
        description: str,
        tags: List[str],
        triggers: List[str],
        instructions: str,
        allowed_tools: Optional[List[str]] = None,
        examples: Optional[str] = None,
        author: Optional[str] = None,
        version: Optional[str] = None,
        required_context: Optional[List[str]] = None,
    ) -> Skill:
        """
        Create a new skill in the database.

        Args:
            skill_id: Unique identifier for the skill
            name: Display name
            description: Brief description
            tags: Categorization tags
            triggers: Auto-trigger conditions
            instructions: Detailed skill instructions
            allowed_tools: List of tool names the skill may use
            examples: Optional markdown examples
            author: Skill author (defaults to "User")
            version: Initial version (defaults to "1.0.0")
            required_context: Optional list of required context keys

        Returns:
            The created Skill object
        """
        from core.skills.sync import PERSONAL_SKILLS_ROOT
        async with AsyncSessionLocal() as session:
            # Create new skill record
            # Personal skills get a real FS source_path so the library's
            # FilesystemBackend can read SKILL.md directly (no per-run sync).
            skill = Skill(
                skill_id=skill_id,
                name=name,
                description=description,
                version=version or "1.0.0",
                author=author or "User",
                source_type=SkillSourceType.PERSONAL,
                # Personal skills live under their owner: `personal/<user id>/<skill>`.
                # The flat root would put a newly created skill outside the only layout
                # the loader reads, which is how the pre-isolation tree looked.
                source_path=str(
                    _personal_dir_for_current_user() / skill_id
                ),
                tags=tags,
                triggers=triggers,
                allowed_tools=allowed_tools or [],
                required_context=required_context or [],
                instructions=instructions,
                examples=examples,
                file_modified_at=datetime.utcnow()
            )
            session.add(skill)
            await session.commit()
            await session.refresh(skill)

            # Index in memory
            self._skills[skill_id] = skill

            # Build tag index
            for tag in tags:
                tag_lower = tag.lower()
                if tag_lower not in self._by_tag:
                    self._by_tag[tag_lower] = set()
                self._by_tag[tag_lower].add(skill_id)

            logger.info(f"Created new skill '{skill_id}'")
            return skill

    def record_usage(self, skill_id: str, invocation_type: str = "explicit",
                     status: str = "success", source: str = "") -> None:
        """Count one use of a skill — the synchronous twin of ``record_execution``.

        Why it exists: `record_execution` is async and **nothing ever called it**, so `skills.usage_count`,
        `last_used_at` and `avg_success_rate` stayed at their defaults forever — the UI showed "0 uses, 0 %" for a
        library that had been read hundreds of times. The two paths that actually serve a skill (`skill(...)` and a
        `read_file` of a skill file) are async and sync respectively, so the counter needs a form both can call.

        What `success` means here: **the skill was served** — found, parsed, and returned to the agent. It is not a
        claim about whether the task the agent was doing worked out, and the API/UI label says so. Recording a
        task-level outcome would need a signal this platform does not have.

        Never raises: a metrics write must not be able to fail the tool call that is being measured.
        """
        try:
            from db.database import SessionLocal
            from models.skill import Skill, SkillExecution, SkillInvocationType
            from sqlalchemy import select as _select

            with SessionLocal() as session:
                skill_obj = session.execute(
                    _select(Skill).where(Skill.skill_id == skill_id)
                ).scalar_one_or_none()
                if skill_obj is None:
                    logger.debug("record_usage: unknown skill %r", skill_id)
                    return
                session.add(SkillExecution(
                    skill_id=skill_obj.id,
                    invocation_type=SkillInvocationType(invocation_type),
                    status=status,
                    trigger_context={"source": source} if source else None,
                ))
                first_use = not (skill_obj.usage_count or 0)
                skill_obj.usage_count = (skill_obj.usage_count or 0) + 1
                skill_obj.last_used_at = datetime.utcnow()
                # The column defaults to 1.0, which reads as "100 % success, never used". Seed the rolling average
                # from the first real outcome instead, so the number means what it says from use #1 onwards.
                rate = 1.0 if skill_obj.avg_success_rate is None else skill_obj.avg_success_rate
                if first_use:
                    skill_obj.avg_success_rate = 1.0 if status == "success" else 0.0
                elif status == "success":
                    skill_obj.avg_success_rate = rate * 0.9 + 0.1
                elif status == "failed":
                    skill_obj.avg_success_rate = rate * 0.9
                session.commit()
                if skill_id in self._skills:
                    self._skills[skill_id].usage_count = skill_obj.usage_count
                    self._skills[skill_id].last_used_at = skill_obj.last_used_at
                    self._skills[skill_id].avg_success_rate = skill_obj.avg_success_rate
        except Exception:                      # metrics are a side effect, never a failure
            logger.debug("record_usage failed for %r", skill_id, exc_info=True)

    async def record_execution(
        self,
        skill_id: str,
        invocation_type: str,
        status: str,
        execution_time_ms: Optional[int] = None,
        error_message: Optional[str] = None,
        match_score: Optional[float] = None,
        match_reason: Optional[str] = None,
        context: Optional[dict] = None,
        agent_id: Optional[str] = None,
        workflow_id: Optional[int] = None,
        task_id: Optional[int] = None
    ):
        """
        Record a skill execution for analytics.

        Args:
            skill_id: The skill that was executed
            invocation_type: 'automatic' or 'explicit'
            status: 'success', 'failed', or 'partial'
            execution_time_ms: How long execution took
            error_message: Error details if failed
            match_score: Confidence score for auto-invocation
            match_reason: Why this skill was selected
            context: Additional context information
            agent_id: Which agent used the skill
            workflow_id: Workflow context
            task_id: Task context
        """
        async with AsyncSessionLocal() as session:
            # Get skill from database
            result = await session.execute(
                select(Skill).where(Skill.skill_id == skill_id)
            )
            skill_obj = result.scalar_one_or_none()

            if not skill_obj:
                logger.warning(f"Cannot record execution for unknown skill '{skill_id}'")
                return

            # Create execution record
            execution = SkillExecution(
                skill_id=skill_obj.id,
                agent_id=agent_id,
                workflow_id=workflow_id,
                task_id=task_id,
                invocation_type=SkillInvocationType(invocation_type),
                trigger_context=context,
                match_score=match_score,
                match_reason=match_reason,
                status=status,
                execution_time_ms=execution_time_ms,
                error_message=error_message
            )
            session.add(execution)

            # Update skill usage metrics
            skill_obj.usage_count += 1
            skill_obj.last_used_at = datetime.utcnow()

            # Update success rate (rolling average)
            if status == 'success':
                skill_obj.avg_success_rate = (
                    skill_obj.avg_success_rate * 0.9 + 1.0 * 0.1
                )
            elif status == 'failed':
                skill_obj.avg_success_rate = (
                    skill_obj.avg_success_rate * 0.9 + 0.0 * 0.1
                )

            await session.commit()

            # Update in-memory cache
            if skill_id in self._skills:
                self._skills[skill_id].usage_count = skill_obj.usage_count
                self._skills[skill_id].last_used_at = skill_obj.last_used_at
                self._skills[skill_id].avg_success_rate = skill_obj.avg_success_rate


# Singleton accessor
_registry_instance: Optional[SkillRegistry] = None


def get_skill_registry() -> SkillRegistry:
    """Get the global skill registry instance."""
    return SkillRegistry.get_instance()
