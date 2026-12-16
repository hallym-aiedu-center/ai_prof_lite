from core.database.client import get_connection


async def ensure_studio_schema() -> None:
    db = await get_connection()
    try:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS lti_login_states (
            state TEXT PRIMARY KEY, nonce TEXT NOT NULL, expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS studio_courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issuer TEXT NOT NULL,
            client_id TEXT NOT NULL,
            deployment_id TEXT NOT NULL,
            context_id TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (issuer, client_id, deployment_id, context_id)
        );
        CREATE TABLE IF NOT EXISTS studio_videos (
            id TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            original_name TEXT NOT NULL,
            relative_path TEXT NOT NULL UNIQUE,
            bytes INTEGER NOT NULL,
            mime TEXT NOT NULL,
            source TEXT NOT NULL CHECK(source IN ('upload', 'api', 'ai')),
            source_lecture_id INTEGER,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(course_pk, source_lecture_id)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_videos_course_created
        ON studio_videos(course_pk, created_at DESC);
        CREATE TABLE IF NOT EXISTS studio_video_materials (
            id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES studio_videos(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            relative_path TEXT NOT NULL UNIQUE,
            bytes INTEGER NOT NULL,
            mime TEXT NOT NULL,
            source_key TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(video_id, source_key)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_materials_video
        ON studio_video_materials(video_id);
        CREATE TABLE IF NOT EXISTS studio_video_progress (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            video_id TEXT NOT NULL REFERENCES studio_videos(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            position_seconds REAL NOT NULL DEFAULT 0,
            max_position_seconds REAL NOT NULL DEFAULT 0,
            duration_seconds REAL NOT NULL DEFAULT 0,
            watched_seconds REAL NOT NULL DEFAULT 0,
            completed INTEGER NOT NULL DEFAULT 0 CHECK(completed IN (0,1)),
            first_watched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_watched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (course_pk, video_id, platform_subject)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_progress_user_recent
        ON studio_video_progress(course_pk, platform_subject, last_watched_at DESC);
        CREATE TABLE IF NOT EXISTS studio_api_keys (
            id TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            secret_hash TEXT NOT NULL UNIQUE,
            label TEXT NOT NULL,
            created_by TEXT NOT NULL,
            revoked_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_studio_keys_course ON studio_api_keys(course_pk);
        CREATE TABLE IF NOT EXISTS studio_lti_users (
            issuer TEXT NOT NULL,
            client_id TEXT NOT NULL,
            deployment_id TEXT NOT NULL,
            subject TEXT NOT NULL,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            PRIMARY KEY (issuer, client_id, deployment_id, subject)
        );
        CREATE TABLE IF NOT EXISTS studio_ai_job_slots (
            id TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            lecture_id INTEGER UNIQUE REFERENCES lectures(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_studio_ai_slots_course_time
        ON studio_ai_job_slots(course_pk,created_at);
        CREATE TABLE IF NOT EXISTS studio_lecture_targets (
            lecture_id INTEGER PRIMARY KEY REFERENCES lectures(id) ON DELETE CASCADE,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            configured_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS studio_console_hidden_courses (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            hidden_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, course_pk)
        );
        """)
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS studio_course_members (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            display_name TEXT,
            role TEXT NOT NULL CHECK(role IN ('learner','instructor')),
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk, platform_subject)
        );
        CREATE TABLE IF NOT EXISTS studio_quizzes (
            id TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            video_id TEXT REFERENCES studio_videos(id) ON DELETE SET NULL,
            source_lecture_id INTEGER,
            title TEXT NOT NULL,
            questions_json TEXT NOT NULL,
            lineitem_url TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(course_pk,source_lecture_id)
        );
        CREATE TABLE IF NOT EXISTS studio_quiz_attempts (
            quiz_id TEXT NOT NULL REFERENCES studio_quizzes(id) ON DELETE CASCADE,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            answers_json TEXT NOT NULL,
            score REAL NOT NULL,
            canvas_sync TEXT NOT NULL DEFAULT 'pending',
            feedback_json TEXT,
            graded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(quiz_id,platform_subject)
        );
        CREATE TABLE IF NOT EXISTS studio_quiz_module_attempts (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            quiz_id TEXT NOT NULL REFERENCES studio_quizzes(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            answers_json TEXT NOT NULL,
            score REAL NOT NULL,
            canvas_sync TEXT NOT NULL DEFAULT 'pending',
            feedback_json TEXT,
            graded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,resource_link_id,platform_subject),
            FOREIGN KEY(course_pk,resource_link_id)
              REFERENCES studio_quiz_links(course_pk,resource_link_id)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_module_attempts_quiz
          ON studio_quiz_module_attempts(course_pk,quiz_id,resource_link_id);
        -- Historical quiz-wide attempts cannot be guessed into a particular
        -- Canvas module. An instructor must explicitly reconcile them.
        CREATE TABLE IF NOT EXISTS studio_quiz_legacy_resolutions (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            quiz_id TEXT NOT NULL REFERENCES studio_quizzes(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            resource_link_id TEXT NOT NULL,
            resolved_by TEXT NOT NULL,
            resolved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,quiz_id,platform_subject),
            FOREIGN KEY(course_pk,resource_link_id)
                REFERENCES studio_quiz_links(course_pk,resource_link_id)
        );
        CREATE TABLE IF NOT EXISTS studio_course_ags (
            course_pk INTEGER PRIMARY KEY REFERENCES studio_courses(id) ON DELETE CASCADE,
            lineitems_url TEXT NOT NULL,
            token_url TEXT NOT NULL,
            scopes_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)
        await db.executescript("""
        -- A Canvas Module item is identified by its signed LTI resource_link.id,
        -- not by context.id, which identifies only the course.
        CREATE TABLE IF NOT EXISTS studio_video_links (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            video_id TEXT NOT NULL REFERENCES studio_videos(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,resource_link_id)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_video_links_video
          ON studio_video_links(course_pk,video_id);
        -- v20: a single Canvas module LTI link may contain many videos.
        -- Keep the original table untouched for safe migration/rollback.
        CREATE TABLE IF NOT EXISTS studio_video_module_items (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            video_id TEXT NOT NULL REFERENCES studio_videos(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,resource_link_id,video_id)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_video_module_items_order
          ON studio_video_module_items(course_pk,resource_link_id,position);

        CREATE TABLE IF NOT EXISTS studio_quiz_links (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            quiz_id TEXT NOT NULL REFERENCES studio_quizzes(id) ON DELETE CASCADE,
            lineitem_url TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,resource_link_id)
        );
        CREATE INDEX IF NOT EXISTS idx_studio_quiz_links_quiz
          ON studio_quiz_links(course_pk,quiz_id);
        CREATE TABLE IF NOT EXISTS studio_quiz_link_titles (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            title TEXT NOT NULL,
            PRIMARY KEY(course_pk,resource_link_id)
        );
        -- ResourceLinkRequest launches also discover empty module links.
        -- Keep their identity independently of the current content binding.
        CREATE TABLE IF NOT EXISTS studio_resource_links (
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            resource_link_id TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('video','quiz')),
            title TEXT NOT NULL DEFAULT '',
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(course_pk,resource_link_id)
        );
        CREATE TABLE IF NOT EXISTS studio_deeplink_states (
            token_hash TEXT PRIMARY KEY,
            course_pk INTEGER NOT NULL REFERENCES studio_courses(id) ON DELETE CASCADE,
            platform_subject TEXT NOT NULL,
            return_url TEXT NOT NULL,
            return_data TEXT,
            client_id TEXT NOT NULL,
            issuer TEXT NOT NULL,
            deployment_id TEXT NOT NULL,
            expires_at INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'quiz' CHECK(kind IN ('video','quiz','mixed'))
        );
        CREATE TABLE IF NOT EXISTS studio_course_nrps (
            course_pk INTEGER PRIMARY KEY REFERENCES studio_courses(id) ON DELETE CASCADE,
            membership_url TEXT NOT NULL,
            token_url TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)
        # v21: keep the latest resume point separate from the farthest watched
        # position. Rewinding must never reset a learner's unlocked seek range.
        async with db.execute("PRAGMA table_info(studio_video_progress)") as cursor:
            progress_cols = {row["name"] for row in await cursor.fetchall()}
        if "max_position_seconds" not in progress_cols:
            await db.execute(
                "ALTER TABLE studio_video_progress ADD COLUMN max_position_seconds REAL NOT NULL DEFAULT 0"
            )
            await db.execute(
                "UPDATE studio_video_progress SET max_position_seconds=position_seconds"
            )
        # v22: one-time recovery of old viewing records. v21 only copied the
        # *last* playback position, which could be near zero after a rewind.
        # Recover completion as a full video, and for pre-frontier history use
        # the best available legacy evidence (watch time and saved position).
        # This runs once per database; it must not turn future replay time into
        # a new seek entitlement or reduce an already recorded frontier.
        await db.execute("""CREATE TABLE IF NOT EXISTS studio_progress_migrations (
            migration TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        async with db.execute(
            "SELECT 1 FROM studio_progress_migrations WHERE migration=?",
            ("v22_legacy_watched_frontier",),
        ) as cursor:
            recovered = await cursor.fetchone()
        if not recovered:
            await db.execute("""UPDATE studio_video_progress
                SET max_position_seconds = MAX(
                    COALESCE(max_position_seconds,0),
                    COALESCE(position_seconds,0),
                    CASE
                      WHEN completed=1 AND duration_seconds>0 THEN duration_seconds
                      WHEN duration_seconds>0 THEN MIN(duration_seconds,MAX(0,watched_seconds))
                      ELSE 0
                    END
                )""")
            await db.execute(
                "INSERT INTO studio_progress_migrations(migration) VALUES(?)",
                ("v22_legacy_watched_frontier",),
            )
        # v19 -> v20: preserve each already-bound video as a playlist entry.
        # Never re-import into a populated resource link (faculty may have edited
        # the playlist since upgrading).
        await db.execute("""INSERT OR IGNORE INTO studio_video_module_items
           (course_pk,resource_link_id,video_id,position)
           SELECT l.course_pk,l.resource_link_id,l.video_id,0 FROM studio_video_links l
           WHERE NOT EXISTS (
              SELECT 1 FROM studio_video_module_items m
              WHERE m.course_pk=l.course_pk AND m.resource_link_id=l.resource_link_id
           )""")
        # Migrate existing v8 databases without dropping one-time selector state.
        async with db.execute("PRAGMA table_info(studio_deeplink_states)") as cursor:
            cols = {row["name"] for row in await cursor.fetchall()}
        if "kind" not in cols:
            await db.execute(
                "ALTER TABLE studio_deeplink_states ADD COLUMN kind TEXT NOT NULL DEFAULT 'quiz'"
            )
        async with db.execute("PRAGMA table_info(studio_quiz_attempts)") as cursor:
            attempt_cols = {row["name"] for row in await cursor.fetchall()}
        if "feedback_json" not in attempt_cols:
            await db.execute(
                "ALTER TABLE studio_quiz_attempts ADD COLUMN feedback_json TEXT"
            )
        # Keep old quiz-only attempts intact. Transfer them to module scope ONLY
        # when a quiz has exactly one known Canvas link. Multiple links are
        # ambiguous and must not be guessed, to avoid false grades/retakes.
        await db.execute("""INSERT OR IGNORE INTO studio_quiz_module_attempts
            (course_pk,resource_link_id,quiz_id,platform_subject,answers_json,
             score,canvas_sync,feedback_json,graded_at)
            SELECT a.course_pk,l.resource_link_id,a.quiz_id,a.platform_subject,
                   a.answers_json,a.score,'pending',a.feedback_json,a.graded_at
            FROM studio_quiz_attempts a
            JOIN studio_quiz_links l ON l.course_pk=a.course_pk AND l.quiz_id=a.quiz_id
            WHERE (SELECT COUNT(*) FROM studio_quiz_links x
                   WHERE x.course_pk=a.course_pk AND x.quiz_id=a.quiz_id)=1""")
        await db.commit()
    finally:
        await db.close()
    # Ensure account-level Canvas integrations for direct unit-test bootstraps
    # as well as the full FastAPI lifespan.
    from core.lti.integrations import ensure_integration_schema

    await ensure_integration_schema()
    from core.lti.canvas_api import ensure_canvas_sync_schema

    await ensure_canvas_sync_schema()
