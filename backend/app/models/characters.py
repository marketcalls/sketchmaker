"""Characters (/characters): looks, generation jobs and director stories.

See docs/CHARACTERS.md. Characters themselves are faceless_character rows
(app/models/faceless.py, one library shared with Faceless Studio and Story
Room); this module adds:

character_look   One sheet of a character: the base identity sheet, or an
                 outfit or art style variant made from it with the identity
                 locked. ``image`` is a stored media entry (the shape of
                 faceless.media.media_entry); private storage for real people.
character_job    One generation: a sheet, a look, a scene image, a scene
                 video, story music or a joined story. Planned with its
                 estimate in USD, submitted to fal, advanced by
                 GET /jobs/{id} and the scheduler tick. ``usd_spent`` is what
                 landed (recorded in usage_log on success only).
character_story  A story planned with the director (a LiteLLM tool loop): the
                 cast, the shot plan (StoryPlan JSON), the chat, the narrator
                 voice and the joined video.

Gallery Image and Video rows made here are ordinary gallery rows; jobs keep
their ids as plain integers, so deleting a gallery item never has to know
about these tables.
"""

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint

from app.database import AUTOINCREMENT, Base


class CharacterLook(Base):
    __tablename__ = "character_look"
    __table_args__ = AUTOINCREMENT

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("user.id"), nullable=False, index=True)
    character_id = Column(Integer, ForeignKey("faceless_character.id", ondelete="CASCADE"), nullable=False,
                          index=True)
    name = Column(String(80), nullable=False)
    kind = Column(String(20), nullable=False, default="base")  # base | outfit | style
    change = Column(Text)  # the wardrobe or art style that differs from the base
    status = Column(String(20), nullable=False, default="pending")  # pending | ready | failed
    image = Column(JSON)  # stored media entry of the sheet
    job_id = Column(Integer)  # character_job.id that made it
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CharacterStory(Base):
    __tablename__ = "character_story"
    __table_args__ = AUTOINCREMENT

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("user.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="Untitled story")
    format = Column(String(20), nullable=False, default="micro_drama")  # micro_drama | animation | story | ad
    aspect = Column(String(10), nullable=False, default="9:16")
    target_seconds = Column(Integer, nullable=False, default=30)
    cast_ids = Column(JSON)  # list of faceless_character ids
    plan = Column(JSON)  # StoryPlan
    plan_version = Column(Integer, nullable=False, default=0)
    # Last 40 {role, content, tools, created_at}: the chat shown on the page, and
    # the history the director is given on its next turn (characters/director.py).
    messages = Column(JSON)
    narrator = Column(JSON)  # {provider, voice, language}
    music = Column(JSON)  # {asset_id, name, duration, mood, source, seconds, job_id} (characters/music.py)
    status = Column(String(20), nullable=False, default="draft")  # draft | producing | stitching | done
    output = Column(JSON)  # {video_id, url, thumbnail_url, duration}
    busy_until = Column(DateTime)
    turns_used = Column(Integer, nullable=False, default=0)
    usd_spent = Column(Float, nullable=False, default=0)  # estimated USD of the work that landed
    is_archived = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, index=True)


class CharacterJob(Base):
    __tablename__ = "character_job"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_character_job_idem"),
        AUTOINCREMENT,
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("user.id"), nullable=False, index=True)
    kind = Column(String(20), nullable=False)  # sheet | look | image | video | music | stitch
    # queued | submitted | finishing | done | failed | cancelled
    status = Column(String(20), nullable=False, default="queued", index=True)
    character_id = Column(Integer, ForeignKey("faceless_character.id", ondelete="SET NULL"), index=True)
    look_id = Column(Integer)
    story_id = Column(Integer, ForeignKey("character_story.id", ondelete="SET NULL"), index=True)
    shot_id = Column(String(20))
    prompt = Column(Text)  # what the user typed, with @tags
    final_prompt = Column(Text)  # what the model got
    inputs = Column(JSON)
    endpoint = Column(String(160))
    arguments = Column(JSON)  # fal arguments, private refs as placeholders
    request_id = Column(String(160))
    quote = Column(JSON)  # {estimated_usd, breakdown, assumptions}
    estimated_usd = Column(Float, nullable=False, default=0)  # the quote, the spoken line included
    usd_spent = Column(Float, nullable=False, default=0)  # recorded in usage_log when it landed
    result = Column(JSON)
    error = Column(Text)  # written for people
    attempts = Column(Integer, nullable=False, default=0)
    idempotency_key = Column(String(80))
    checked_at = Column(DateTime)
    submitted_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
