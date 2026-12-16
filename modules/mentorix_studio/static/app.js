
'use strict';
(() => {
  const root = document.getElementById('studio');
    const resourceLinkId = (root.dataset.resourceLinkId || '').trim();
  if (!root) return;
  let token = root.dataset.token;
  const teacher = root.dataset.instructor === 'true';
  const mode = root.dataset.mode === 'quiz' ? 'quiz' : 'video';
  const context = root.dataset.context || '';
  let launchQuiz = root.dataset.launchQuiz || '';
  let quizModuleUnbound = root.dataset.moduleQuizUnbound === 'true';
  delete root.dataset.moduleQuizUnbound;
  let launchVideo = root.dataset.launchVideo || '';
  const moduleVideo = root.dataset.videoModule === 'true';
  let videoModuleUnbound = root.dataset.moduleVideoUnbound === 'true';
  delete root.dataset.moduleVideoUnbound;
  delete root.dataset.videoModule;
  delete root.dataset.launchQuiz;
  delete root.dataset.launchVideo;
  const canvasOrigin = root.dataset.parentOrigin || '';
  delete root.dataset.token;
  delete root.dataset.context;
  delete root.dataset.parentOrigin;

  const el = id => document.getElementById(id);

  const node = (tag, content, className) => {
    const n = document.createElement(tag);
    if (content !== undefined && content !== null)
      n.textContent = String(content);
    if (className) n.className = className;
    return n;
  };

  const message = value => {
    el('message').textContent = value || '';
    requestResize();
  };

  const api = async (url, options = {}) => {
    const response = await fetch(url, {
      ...options,
      cache: 'no-store',
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options.headers || {})
      }
    });

    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      const detail = typeof body.detail === 'string'
        ? body.detail
        : (body.detail?.message || `요청 실패 (${response.status})`);

      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }

    return response.status === 204 ? null : response.json();
  };

  // Canvas iframe 크기 조정
  let resizeTimer;
  let lastHeight = -1;

  function requestResize() {
    if (!canvasOrigin || window.parent === window) return;

    clearTimeout(resizeTimer);

    resizeTimer = setTimeout(() => {
      const height = Math.ceil(Math.max(
        document.body.scrollHeight,
        document.documentElement.scrollHeight,
        root.getBoundingClientRect().bottom + window.scrollY + 24
      ));

      if (Math.abs(height - lastHeight) < 2) return;

      lastHeight = height;

      window.parent.postMessage({
        subject: 'lti.frameResize',
        height
      }, canvasOrigin);
    }, 110);
  }

  if ('ResizeObserver' in window)
    new ResizeObserver(requestResize).observe(root);

  if ('MutationObserver' in window)
    new MutationObserver(requestResize).observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['hidden', 'class']
    });

  window.addEventListener('resize', requestResize);
  window.addEventListener('load', requestResize);

  // 영상 플레이어
  const player = el('video-player');

  player.controls = false;
  player.disablePictureInPicture = true;
  player.playbackRate = 1;

  const seek = el('video-seek');

  let maxWatchedPosition = 0;
  let lastPlaybackTime = null;

  function boundedSeek(position) {
    if (!Number.isFinite(position)) return;

    const cap = Math.min(
      maxWatchedPosition,
      Number.isFinite(player.duration)
        ? player.duration
        : maxWatchedPosition
    );

    player.currentTime = Math.max(0, Math.min(position, cap));
    lastPlaybackTime = null;
    updateSeekUI();
  }

  function updateSeekUI() {
    const duration = Number.isFinite(player.duration)
      ? player.duration
      : 0;

    seek.max = String(duration || 100);
    seek.value = String(
      Math.min(Number(player.currentTime) || 0, duration || 100)
    );

    const viewed = duration
      ? Math.min(100, 100 * maxWatchedPosition / duration)
      : 0;

    const played = duration
      ? Math.min(100, 100 * (player.currentTime || 0) / duration)
      : 0;

    seek.style.setProperty('--watched-percent', `${viewed}%`);
    seek.style.setProperty('--play-percent', `${played}%`);

    el('seek-watched-label').textContent =
      `시청 가능 구간 ${clock(maxWatchedPosition)}까지`;

    el('play-clock').textContent =
      `${clock(player.currentTime)} / ${clock(duration)}`;
  }

  seek.addEventListener('input', () => {
    const desired = Number(seek.value);

    if (!Number.isFinite(desired)) return;

    if (desired > maxWatchedPosition + 0.5) {
      el('player-status').textContent =
        '시청하지 않은 구간은 건너뛸 수 없습니다';
    }

    boundedSeek(Math.min(desired, maxWatchedPosition));
  });

  player.addEventListener('seeking', () => {
    if (player.currentTime > maxWatchedPosition + 0.6) {
      boundedSeek(maxWatchedPosition);
      el('player-status').textContent =
        '시청하지 않은 구간은 건너뛸 수 없습니다';
    } else {
      lastPlaybackTime = null;
      updateSeekUI();
    }
  });

  player.addEventListener('ratechange', () => {
    if (player.playbackRate !== 1)
      player.playbackRate = 1;
  });

  el('toggle-play').addEventListener('click', () =>
    player.paused ? player.play() : player.pause()
  );

  el('toggle-mute').addEventListener('click', () => {
    player.muted = !player.muted;
    el('toggle-mute').textContent =
      player.muted ? '음소거 해제' : '음소거';
  });

  player.addEventListener('timeupdate', () => {
    if (
      !player.seeking &&
      !player.paused &&
      lastPlaybackTime !== null
    ) {
      const delta = player.currentTime - lastPlaybackTime;

      if (
        delta >= 0 &&
        delta < 2.5 &&
        player.currentTime <= maxWatchedPosition + 2.5
      ) {
        maxWatchedPosition = Math.max(
          maxWatchedPosition,
          player.currentTime
        );
      }
    }

    lastPlaybackTime = player.currentTime;
    updateSeekUI();
  });

  let catalog = [];
  let videoCatalogAll = [];
  let selectedVideoModule = null;
  let selectedQuizModule = null;
  let completedQuizIds = new Set();
  let quizAttempts = new Map();

  function renderModuleTabs(hostId, content, selected, onSelect) {
    const host = el(hostId);
    host.replaceChildren();

    const byModule = new Map();

    for (const item of content) {
      const key = item.module_key || item.video_id || item.id;

      if (!byModule.has(key))
        byModule.set(key, {
          title: item.module_title || item.title,
          count: 0
        });

      byModule.get(key).count++;
    }

    for (const [key, info] of byModule) {
      const button = node(
        'button',
        info.title,
        'content-module-button' +
          (key === selected ? ' is-active' : '')
      );

      button.type = 'button';
      button.setAttribute(
        'aria-pressed',
        String(key === selected)
      );

      button.addEventListener('click', () => onSelect(key));
      host.append(button);
    }

    host.hidden =
      byModule.size <= 1 ||
      Boolean(launchQuiz || launchVideo);

    return byModule;
  }

  let currentVideo = null;
  let watchedBuffer = 0;
  let previousTime = null;
  let saving = false;
  let pending = false;

  const minutes = seconds =>
    `${Math.floor(Number(seconds || 0) / 60)}분`;

  const clock = seconds => {
    const total = Math.max(
      0,
      Math.floor(Number(seconds) || 0)
    );

    return `${Math.floor(total / 60)}:${String(
      total % 60
    ).padStart(2, '0')}`;
  };

  const pct = video =>
    video.completed
      ? 100
      : (
          Number(video.duration_seconds) > 0
            ? Math.min(
                100,
                Math.round(
                  100 *
                  Math.max(
                    Number(video.max_position_seconds || 0),
                    Number(video.position_seconds || 0)
                  ) /
                  Number(video.duration_seconds)
                )
              )
            : 0
        );

  // 학습 진행률 저장
  async function flushProgress(ended = false) {
    if (!currentVideo) return;

    if (saving) {
      pending = true;
      return;
    }

    const videoId = currentVideo;
    const seconds = Math.min(watchedBuffer, 30);

    watchedBuffer = Math.max(0, watchedBuffer - seconds);
    saving = true;

    try {
      const result = await api(
        `/studio/api/videos/${encodeURIComponent(videoId)}/progress`,
        {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            position_seconds:
              Number.isFinite(player.currentTime)
                ? player.currentTime
                : 0,
            duration_seconds:
              Number.isFinite(player.duration)
                ? player.duration
                : 0,
            playing_seconds: seconds,
            ended
          })
        }
      );

      const item = catalog.find(v => v.id === videoId);

      if (item) Object.assign(item, result);

      if (currentVideo === videoId) {
        maxWatchedPosition = Math.max(
          maxWatchedPosition,
          Number(result.max_position_seconds || 0)
        );

        updateSeekUI();
      }

      el('player-progress').textContent =
        `${
          result.completed
            ? 100
            : Math.min(
                100,
                Math.round(
                  100 *
                  (result.max_position_seconds || 0) /
                  (result.duration_seconds || 1)
                )
              )
        }% 시청`;

    } catch (err) {
      watchedBuffer += seconds;

      if (!document.hidden)
        message(`시청 기록 저장 실패: ${err.message}`);

    } finally {
      saving = false;

      if (pending) {
        pending = false;
        flushProgress().catch(() => {});
      }
    }
  }

  player.addEventListener('timeupdate', () => {
    const now = player.currentTime;

    if (
      !player.paused &&
      !player.seeking &&
      previousTime !== null
    ) {
      const delta = now - previousTime;

      if (delta > 0 && delta < 2.5)
        watchedBuffer += delta;
    }

    previousTime = now;

    if (watchedBuffer >= 8)
      flushProgress().catch(() => {});
  });

  player.addEventListener('seeking', () => {
    previousTime = null;
  });

  player.addEventListener('pause', () => {
    flushProgress().catch(() => {});
  });

  player.addEventListener('ended', () => {
    flushProgress(true).catch(() => {});
    el('player-status').textContent = '시청 완료';
  });

  player.addEventListener('play', () => {
    previousTime = player.currentTime;
    el('player-status').textContent = '재생 중';
  });

  player.addEventListener('loadedmetadata', requestResize);

  document.addEventListener('visibilitychange', () => {
    if (document.hidden)
      flushProgress().catch(() => {});
  });

  setInterval(() => {
    if (currentVideo && !player.paused)
      flushProgress().catch(() => {});
  }, 10000);

  // 탭 관리
  const tabNames = mode === 'quiz'
    ? [
        'quiz',
        ...(teacher ? ['quizadmin', 'grades'] : [])
      ]
    : [
        'watch',
        'history',
        ...(
          teacher
            ? [
                ...(moduleVideo ? ['playlist'] : []),
                'attendance',
                'manage'
              ]
            : []
        )
      ];

  function selectTab(selected) {
    if (!tabNames.includes(selected)) return;

    if (selected !== 'watch' && !player.paused)
      player.pause();

    for (
      const name of [
        'watch',
        'history',
        'quiz',
        ...(
          teacher
            ? [
                ...(moduleVideo ? ['playlist'] : []),
                'attendance',
                'quizadmin',
                'grades',
                'manage'
              ]
            : []
        )
      ]
    ) {
      const active =
        selected === name &&
        tabNames.includes(name);

      el(`${name}-panel`).hidden = !active;

      const tab = el(`tab-${name}`);

      tab.hidden = !tabNames.includes(name);
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    }

    message('');

    if (selected === 'playlist')
      loadModulePlaylistChoices()
        .catch(err => message(err.message));

    if (selected === 'history')
      loadHistory().catch(err => message(err.message));

    if (selected === 'watch')
      loadVideos().catch(err => message(err.message));

    if (selected === 'attendance')
      loadAttendance().catch(err => message(err.message));

    if (selected === 'quizadmin' && !quizAdminLoaded)
      loadQuizAdmin().catch(err => message(err.message));

    if (selected === 'grades' && !quizGradesLoaded)
      loadQuizGrades().catch(err => message(err.message));

    if (selected === 'quiz')
      loadQuizzes().catch(err => message(err.message));

    requestResize();
  }

  tabNames.forEach((name, index) => {
    const tab = el(`tab-${name}`);

    tab.addEventListener('click', () => selectTab(name));

    tab.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key))
        return;

      event.preventDefault();

      const offset =
        event.key === 'ArrowRight' ? 1 : -1;

      const next = tabNames[
        (index + offset + tabNames.length) %
        tabNames.length
      ];

      el(`tab-${next}`).focus();
      selectTab(next);
    });
  });

  // 영상 재생
  async function playVideo(video) {
    if (currentVideo && currentVideo !== video.id)
      await flushProgress();

    try {
      const data = await api(
        `/studio/api/videos/${encodeURIComponent(video.id)}/play`,
        { method: 'POST' }
      );

      player.pause();
      player.src = data.url;

      el('play-controls').hidden = false;

      maxWatchedPosition = Math.max(
        0,
        Number(video.max_position_seconds || 0),
        Number(video.position_seconds || 0),
        video.completed
          ? Number(video.duration_seconds || 0)
          : 0
      );

      lastPlaybackTime = null;
      updateSeekUI();

      player.hidden = false;
      el('player-placeholder').hidden = true;
      el('playing-title').textContent = video.title;
      el('player-status').textContent = '재생 준비';
      el('player-progress').textContent =
        `${pct(video)}% 시청`;

      currentVideo = video.id;

      loadMaterials(video.id).catch(err => {
        if (currentVideo === video.id)
          el('material-list').textContent = err.message;
      });

      previousTime = null;
      watchedBuffer = 0;

      const resumePosition =
        Number(video.position_seconds || 0);

      player.onloadedmetadata = () => {
        if (
          video.completed &&
          Number.isFinite(player.duration)
        ) {
          maxWatchedPosition = Math.max(
            maxWatchedPosition,
            player.duration
          );
        }

        if (
          resumePosition > 5 &&
          resumePosition < player.duration - 5
        ) {
          boundedSeek(resumePosition);

          el('player-status').textContent =
            `${clock(resumePosition)}부터 이어보기`;
        }

        updateSeekUI();
        requestResize();
      };

      el('videos')
        .querySelectorAll('.video-card')
        .forEach(card => {
          card.classList.toggle(
            'is-current',
            card.dataset.videoId === video.id
          );
        });

      el('videos')
        .querySelectorAll('.video-select')
        .forEach(button => {
          button.setAttribute(
            'aria-pressed',
            String(button.dataset.videoId === video.id)
          );
        });

      message('');

      await player.play().catch(() => {});

      requestResize();

      if (
        window.matchMedia('(max-width: 760px)').matches
      ) {
        el('player-section').scrollIntoView({
          behavior: 'smooth',
          block: 'nearest'
        });
      }

    } catch (err) {
      message(err.message);
    }
  }

  // 수업자료
  async function loadMaterials(videoId) {
    const section = el('video-materials');
    const host = el('material-list');

    if (!section || !host) return;

    section.hidden = false;
    host.textContent = '수업자료를 불러오는 중...';

    if (el('material-upload-form'))
      el('material-upload-form').reset();

    const result = await api(
      `/studio/api/videos/${encodeURIComponent(videoId)}/materials`
    );

    if (currentVideo !== videoId) return;

    host.replaceChildren();

    if (!result.materials.length)
      host.append(
        node('p', '등록된 수업자료가 없습니다.', 'muted')
      );

    for (const material of result.materials) {
      const row = node('div', null, 'material-row');

      const size =
        material.bytes < 1048576
          ? `${Math.ceil(material.bytes / 1024)} KB`
          : `${(material.bytes / 1048576).toFixed(1)} MB`;

      row.append(
        node('span', `${material.name} (${size})`)
      );

      const button = node(
        'button',
        '다운로드',
        'secondary'
      );

      button.type = 'button';

      button.setAttribute(
        'aria-label',
        `${material.name} 다운로드`
      );

      button.addEventListener('click', async () => {
        button.disabled = true;

        try {
          const data = await api(
            `/studio/api/videos/${encodeURIComponent(videoId)}/materials/${encodeURIComponent(material.id)}/download`,
            { method: 'POST' }
          );

          const link = document.createElement('a');

          link.href = data.url;
          link.download = material.name;

          document.body.append(link);
          link.click();
          link.remove();

        } catch (err) {
          message(err.message);

        } finally {
          button.disabled = false;
        }
      });

      row.append(button);
      host.append(row);
    }

    requestResize();
  }

  // Canvas 모듈 영상 목록
  function renderVideoModuleChoices(available, selectedIds) {
    if (!teacher || !moduleVideo) return;

    const host = el('video-module-choices');

    if (!host) return;

    host.replaceChildren();

    const chosen = new Set(selectedIds || []);

    if (!available.length) {
      host.append(
        node(
          'p',
          '강좌에 등록된 영상이 없습니다. 영상 업로드 탭에서 영상을 추가하세요.',
          'muted'
        )
      );
      return;
    }

    const order = new Map(
      (selectedIds || []).map((id, idx) => [id, idx])
    );

    const sorted = [...available].sort(
      (a, b) =>
        (
          order.has(a.id)
            ? order.get(a.id)
            : Infinity
        ) -
        (
          order.has(b.id)
            ? order.get(b.id)
            : Infinity
        )
    );

    for (const video of sorted) {
      const label = node(
        'label',
        null,
        'module-video-choice'
      );

      const checkbox = node('input');

      checkbox.type = 'checkbox';
      checkbox.name = 'module_video_id';
      checkbox.value = video.id;
      checkbox.checked = chosen.has(video.id);

      label.append(
        checkbox,
        node('span', video.title)
      );

      host.append(label);
    }
  }

  async function loadModulePlaylistChoices() {
    if (!teacher || !moduleVideo) return;

    const result = await api('/studio/api/videos');

    videoModuleUnbound = result.module_bound === false;

    renderVideoModuleChoices(
      result.available_videos || [],
      result.selected_video_ids || []
    );
  }

  // 강의 영상 목록
  async function loadVideos() {
    const result = await api('/studio/api/videos');

    videoCatalogAll = result.videos || [];
    videoModuleUnbound = result.module_bound === false;

    if (teacher && moduleVideo) {
      renderVideoModuleChoices(
        result.available_videos || [],
        result.selected_video_ids || []
      );
    }

    el('video-module-tabs').hidden = true;

    catalog = videoCatalogAll;

    el('player-section').hidden = false;

    if (
      currentVideo &&
      !catalog.some(v => v.id === currentVideo)
    ) {
      player.pause();
      player.removeAttribute('src');
      player.load();

      currentVideo = null;

      player.hidden = true;
      el('player-placeholder').hidden = false;
      el('play-controls').hidden = true;
    }

    const host = el('videos');
    host.replaceChildren();

    el('video-count').textContent =
      `${catalog.length}개 영상`;

    if (!catalog.length) {
      host.append(
        node(
          'p',
          moduleVideo
            ? (
                teacher
                  ? '모듈 영상 목록 설정 탭에서 영상을 선택하세요.'
                  : '교수자가 아직 이 모듈에 영상을 등록하지 않았습니다.'
              )
            : '아직 등록된 강의 영상이 없습니다.',
          'empty-state'
        )
      );

      requestResize();
      return;
    }

    for (const [index, video] of catalog.entries()) {
      const card = node(
        'article',
        null,
        `video-card${
          currentVideo === video.id ? ' is-current' : ''
        }`
      );

      card.dataset.videoId = video.id;

      const button = node(
        'button',
        null,
        'video-select'
      );

      button.type = 'button';
      button.dataset.videoId = video.id;

      button.setAttribute(
        'aria-label',
        `${video.title} 시청`
      );

      button.setAttribute(
        'aria-pressed',
        String(currentVideo === video.id)
      );

      const thumb = node(
        'span',
        null,
        'video-thumb'
      );

      thumb.append(
        node(
          'span',
          String(index + 1).padStart(2, '0'),
          'video-number'
        ),
        node('span', '▶', 'video-thumb-play')
      );

      const info = node(
        'span',
        null,
        'video-info'
      );

      const label = ({
        ai: 'AI 제작',
        upload: '직접 업로드',
        api: '외부 업로드'
      })[video.source] || '강의 영상';

      info.append(
        node('span', video.title, 'video-title'),
        node('span', label, 'video-meta')
      );

      const line = node(
        'span',
        null,
        'video-progress-line'
      );

      const fill = node(
        'span',
        null,
        'video-progress-fill'
      );

      fill.style.width = `${pct(video)}%`;

      line.append(fill);

      info.append(
        line,
        node(
          'span',
          video.completed
            ? '시청 완료'
            : (
                video.position_seconds > 0
                  ? `${pct(video)}% 시청 · 이어보기`
                  : '시청 전'
              ),
          'video-progress-text'
        )
      );

      button.append(thumb, info);

      button.addEventListener(
        'click',
        () => playVideo(video)
      );

      card.append(button);
      host.append(card);
    }

    requestResize();
  }

  // 시청 기록
  async function loadHistory() {
    const result = await api('/studio/api/history');
    const history = result.history || [];

    el('history-count').textContent =
      String(history.length);

    el('history-done').textContent =
      String(history.filter(v => v.completed).length);

    el('history-time').textContent = minutes(
      history.reduce(
        (sum, v) =>
          sum + Number(v.watched_seconds || 0),
        0
      )
    );

    const host = el('history-list');
    host.replaceChildren();

    if (!history.length) {
      host.append(
        node(
          'div',
          '시청한 영상이 없습니다. 강의 영상 탭에서 영상을 선택하세요.',
          'empty-state'
        )
      );
    }

    for (const video of history) {
      const row = node(
        'article',
        null,
        'history-card'
      );

      const main = node(
        'div',
        null,
        'history-copy'
      );

      const lastSeen = video.last_watched_at
        ? ` · 최근 시청 ${video.last_watched_at}`
        : '';

      main.append(
        node('strong', video.title),
        node(
          'span',
          `${
            video.completed
              ? '시청 완료'
              : `${pct(video)}% 진행`
          } · 이어보기 ${clock(video.position_seconds)} · 재생 시간 ${minutes(video.watched_seconds)}${lastSeen}`,
          'muted'
        )
      );

      const bar = node(
        'div',
        null,
        'history-bar'
      );

      const fill = node(
        'div',
        null,
        'history-bar-fill'
      );

      fill.style.width = `${pct(video)}%`;
      bar.append(fill);
      main.append(bar);

      const action = node(
        'button',
        video.completed ? '다시 보기' : '이어보기',
        'quiet-button'
      );

      action.type = 'button';

      action.addEventListener('click', async () => {
        selectTab('watch');

        const selected = catalog.find(
          v => v.id === video.video_id
        );

        if (selected)
          await playVideo(selected);
      });

      row.append(main, action);
      host.append(row);
    }

    requestResize();
  }

  el('refresh-history').addEventListener(
    'click',
    () => loadHistory().catch(err => message(err.message))
  );

  // 퀴즈 목록
  let quizzes = [];
  let activeQuizId = null;

  async function loadQuizzes() {
    const [result, attempts] = await Promise.all([
      api('/studio/api/quizzes'),
      api('/studio/api/quizzes/attempts/me')
    ]);

    const allQuizzes = result.quizzes || [];

    quizAttempts = new Map(
      (attempts.attempts || []).map(
        item => [item.quiz_id, item]
      )
    );

    completedQuizIds = new Set(quizAttempts.keys());

    if (launchQuiz) {
      selectedQuizModule =
        allQuizzes.find(
          q => q.id === launchQuiz
        )?.module_key || null;
    } else if (
      !allQuizzes.some(
        q => q.module_key === selectedQuizModule
      )
    ) {
      selectedQuizModule =
        allQuizzes[0]?.module_key || null;
    }

    renderModuleTabs(
      'quiz-module-tabs',
      allQuizzes,
      selectedQuizModule,
      key => {
        selectedQuizModule = key;

        el('quiz-answer-form').hidden = true;
        el('quiz-results').hidden = true;

        activeQuizId = null;

        loadQuizzes().catch(
          err => message(err.message)
        );
      }
    );

    quizzes = allQuizzes.filter(
      q => q.module_key === selectedQuizModule
    );

    if (launchQuiz) {
      quizzes = allQuizzes.filter(
        q => q.id === launchQuiz
      );
    }

    const host = el('quiz-list');
    host.replaceChildren();

    if (quizModuleUnbound) {
      el('quiz-module-tabs').hidden = true;
      el('quiz-answer-form').hidden = true;
      el('quiz-results').hidden = true;
      el('quiz-attempts').hidden = true;

      if (!teacher) {
        host.append(
          node(
            'p',
            '이 모듈에 연결된 퀴즈가 없습니다. 교수자가 먼저 퀴즈를 연결해야 합니다.',
            'empty-state'
          )
        );
      } else {
        const form = node(
          'form',
          null,
          'panel'
        );

        const heading = node(
          'h3',
          '이 Canvas 모듈에 연결할 퀴즈 선택'
        );

        const description = node(
          'p',
          '이 모듈 항목에만 적용됩니다. 다른 모듈 항목은 별도로 선택합니다.',
          'muted'
        );

        const selector = node('select');

        selector.required = true;
        selector.name = 'quiz_id';

        for (const q of allQuizzes) {
          const option = node(
            'option',
            q.title
          );

          option.value = q.id;
          selector.append(option);
        }

        const button = node(
          'button',
          '이 모듈에 퀴즈 연결'
        );

        button.type = 'submit';
        button.disabled = !allQuizzes.length;

        form.append(
          heading,
          description,
          selector,
          button
        );

        form.addEventListener('submit', async event => {
          event.preventDefault();
          button.disabled = true;

          try {
            const result = await api(
              '/studio/api/instructor/module-quiz-bind',
              {
                method: 'POST',
                headers: {
                  'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                  quiz_id: selector.value
                })
              }
            );

            token = result.session_token;
            launchQuiz = result.quiz_id;
            quizModuleUnbound = false;

            quizAdminLoaded = false;
            quizGradesLoaded = false;

            root.classList.add('quiz-only');

            selectTab('quiz');
            await loadQuizzes();

          } catch (err) {
            message(err.message);
            button.disabled = false;
          }
        });

        host.append(form);
      }

      requestResize();
      return;
    }

    if (!quizzes.length) {
      host.append(
        node(
          'p',
          '등록된 퀴즈가 없습니다.',
          'empty-state'
        )
      );
    }

    if (launchQuiz) {
      const quiz = quizzes.find(
        q => q.id === launchQuiz
      );

      if (!quiz) {
        message(
          'Canvas 과제에 연결된 퀴즈가 현재 강좌에 없습니다.'
        );
        return;
      }

      host.hidden = true;

      if (!teacher && activeQuizId !== quiz.id) {
        if (completedQuizIds.has(quiz.id))
          showSavedResult(quiz.id);
        else
          openQuiz(quiz);
      }

      if (teacher) {
        host.replaceChildren(
          node(
            'p',
            `교수자 미리보기: ${quiz.title} (${quiz.question_count}문항)`,
            'history-card'
          )
        );
      }

      el('quiz-attempts').hidden = true;

      requestResize();
      return;
    }

    for (const quiz of quizzes) {
      const row = node(
        'article',
        null,
        'history-card'
      );

      row.append(
        node(
          'strong',
          `${quiz.title} (${quiz.question_count}문항)`
        )
      );

      if (!teacher) {
        const submitted =
          completedQuizIds.has(quiz.id);

        const start = node(
          'button',
          submitted
            ? '응시 완료 · 결과 보기'
            : '퀴즈 응시',
          'quiet-button'
        );

        start.type = 'button';

        start.addEventListener(
          'click',
          () =>
            submitted
              ? showSavedResult(quiz.id)
              : openQuiz(quiz)
        );

        row.append(start);
      }

      host.append(row);
    }

    const history = el('quiz-attempts');
    history.replaceChildren();

    for (
      const attempt of
      (attempts.attempts || []).filter(
        a =>
          (a.video_id || `quiz:${a.quiz_id}`) ===
          selectedQuizModule
      )
    ) {
      const row = node(
        'div',
        null,
        'history-card'
      );

      row.append(
        node(
          'strong',
          `${attempt.title}: ${attempt.score}점`
        )
      );

      if (attempt.feedback?.summary) {
        row.append(
          node(
            'p',
            attempt.feedback.summary,
            'muted'
          )
        );
      }

      history.append(row);
    }

    requestResize();
  }

  async function showSavedResult(id) {
    try {
      const saved = await api(
        `/studio/api/quizzes/${encodeURIComponent(id)}/result`
      );

      activeQuizId = id;
      showQuizResult(saved);

    } catch (err) {
      message(err.message);
    }
  }

  function openQuiz(quiz) {
    if (completedQuizIds.has(quiz.id)) {
      showSavedResult(quiz.id);
      return;
    }

    activeQuizId = quiz.id;

    el('quiz-results').hidden = true;
    el('quiz-answer-form').hidden = false;
    el('quiz-title').textContent = quiz.title;

    const host = el('quiz-questions');
    host.replaceChildren();

    quiz.questions.forEach((q, index) => {
      const field = node(
        'fieldset',
        null,
        'quiz-question'
      );

      field.append(
        node(
          'legend',
          `${index + 1}. ${q.question}`
        )
      );

      q.choices.forEach((choice, cidx) => {
        const label = node(
          'label',
          null,
          'quiz-option'
        );

        const input = document.createElement('input');

        input.type = 'radio';
        input.name = `q${index}`;
        input.value = String(cidx);
        input.required = true;

        label.append(
          input,
          document.createTextNode(choice)
        );

        field.append(label);
      });

      host.append(field);
    });

    requestResize();
  }

  el('close-quiz').addEventListener('click', () => {
    el('quiz-answer-form').hidden = true;
    activeQuizId = null;
    requestResize();
  });

  // 퀴즈 제출
  let quizSubmitting = false;

  const quizSubmitOverlay = el('quiz-submit-overlay');

  const quizSubmitButton = el('quiz-answer-form')
    .querySelector('button[type="submit"]');

  function setQuizSubmitting(submitting) {
    quizSubmitting = submitting;
    quizSubmitButton.disabled = submitting;
    el('close-quiz').disabled = submitting;

    el('quiz-answer-form').setAttribute(
      'aria-busy',
      String(submitting)
    );

    quizSubmitOverlay.hidden = !submitting;

    document.body.classList.toggle(
      'quiz-submitting',
      submitting
    );

    if (submitting)
      quizSubmitOverlay.focus({
        preventScroll: true
      });

    requestResize();
  }

  el('quiz-answer-form').addEventListener(
    'submit',
    async event => {
      event.preventDefault();

      if (quizSubmitting || !activeQuizId) return;

      const submittedQuizId = activeQuizId;

      const quiz = quizzes.find(
        item => item.id === submittedQuizId
      );

      if (!quiz) {
        message(
          '퀴즈 정보를 찾을 수 없습니다. 다시 접속해 주세요.'
        );
        return;
      }

      const form = el('quiz-answer-form');

      const answers = quiz.questions.map(
        (_, i) =>
          Number(form.elements[`q${i}`].value)
      );

      if (
        !confirm(
          '답안을 제출하면 다시 응시할 수 없습니다. 제출할까요?'
        )
      ) return;

      message('');
      setQuizSubmitting(true);

      try {
        const result = await api(
          `/studio/api/quizzes/${encodeURIComponent(submittedQuizId)}/submit`,
          {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json'
            },
            body: JSON.stringify({ answers })
          }
        );

        completedQuizIds.add(submittedQuizId);
        showQuizResult(result);

        loadQuizzes().catch(
          err => message(err.message)
        );

      } catch (err) {
        if (
          err.status === 409 &&
          /과거 응시|모듈 연결|기존 응시 기록/.test(
            err.message
          )
        ) {
          message(err.message);

          el('quiz-answer-form').hidden = true;
          activeQuizId = null;

          requestResize();

        } else if (
          err.message.includes('이미 응시한 퀴즈') ||
          err.message.includes('이미 제출')
        ) {
          completedQuizIds.add(submittedQuizId);

          try {
            const saved = await api(
              `/studio/api/quizzes/${encodeURIComponent(submittedQuizId)}/result`
            );

            activeQuizId = submittedQuizId;
            showQuizResult(saved);

          } catch (lookupError) {
            message(lookupError.message);
          }

        } else {
          try {
            const saved = await api(
              `/studio/api/quizzes/${encodeURIComponent(submittedQuizId)}/result`
            );

            completedQuizIds.add(submittedQuizId);

            activeQuizId = submittedQuizId;
            showQuizResult(saved);

          } catch (_) {
            message(
              `제출 결과를 확인할 수 없습니다: ${err.message}. 새로고침 후 응시 기록을 확인해 주세요.`
            );
          }
        }

      } finally {
        setQuizSubmitting(false);
      }
    }
  );

  function showQuizResult(result) {
    el('quiz-answer-form').hidden = true;
    el('quiz-results').hidden = false;

    const results = el('quiz-results');

    results.replaceChildren(
      node(
        'h3',
        `채점 결과: ${result.score}점 (${result.correct}/${result.total})`
      )
    );

    if (result.feedback) {
      const advice = node(
        'section',
        null,
        'quiz-ai-feedback'
      );

      advice.append(
        node(
          'h4',
          result.feedback.source === 'ai'
            ? 'AI 학습 피드백'
            : '학습 피드백'
        )
      );

      advice.append(
        node('p', result.feedback.summary)
      );

      for (
        const [heading, key] of [
          ['잘 이해한 부분', 'strengths'],
          ['보완할 부분', 'improvements'],
          ['다음 학습', 'next_steps']
        ]
      ) {
        if (result.feedback[key]) {
          const item = node(
            'div',
            null,
            'quiz-feedback-item'
          );

          item.append(
            node('strong', heading),
            node('p', result.feedback[key])
          );

          advice.append(item);
        }
      }

      results.append(advice);
    }

    const review = node(
      'section',
      null,
      'quiz-review'
    );

    review.append(
      node('h4', '문항별 채점 및 해설')
    );

    for (const item of (result.review || [])) {
      const box = node(
        'article',
        null,
        `quiz-review-item ${
          item.is_correct
            ? 'is-correct'
            : 'is-wrong'
        }`
      );

      box.append(
        node(
          'strong',
          `${item.number}번 · ${
            item.is_correct ? '정답' : '오답'
          }`
        )
      );

      box.append(node('p', item.question));
      box.append(
        node('p', `내 답: ${item.student_answer}`)
      );

      if (!item.is_correct) {
        box.append(
          node('p', `정답: ${item.correct_answer}`)
        );
      }

      box.append(
        node('p', `해설: ${item.explanation}`, 'muted')
      );

      review.append(box);
    }

    results.append(review);
    requestResize();
  }

  // 학생별 시청 현황
  async function loadAttendance() {
    if (!teacher) return;

    const data = await api(
      '/studio/api/instructor/learning'
    );

    const rows = el('attendance-rows');
    rows.replaceChildren();

    for (const m of data.learners) {
      const tr = node('tr');

      [
        m.display_name || '이름 미제공',
        m.viewed_count,
        m.completed_count,
        minutes(m.watched_seconds),
        m.last_seen_at || '-'
      ].forEach(v =>
        tr.append(node('td', v))
      );

      rows.append(tr);
    }

    const details = el('attendance-details');
    details.replaceChildren();

    for (const v of data.details) {
      const tr = node('tr');

      [
        v.student || '이름 미제공',
        v.title,
        `${pct(v)}%`,
        minutes(v.watched_seconds),
        v.completed ? '완료' : '학습 중'
      ].forEach(x =>
        tr.append(node('td', x))
      );

      details.append(tr);
    }

    requestResize();
  }

  // 퀴즈 관리
  let activeEditQuiz = null;
  let quizAdminLoaded = false;
  let quizGradesLoaded = false;
  let quizAdminRequest = null;
  let quizGradesRequest = null;

  el('quiz-edit-cancel')?.addEventListener(
    'click',
    () => {
      el('quiz-edit-form').hidden = true;
      activeEditQuiz = null;
      requestResize();
    }
  );

  el('quiz-edit-form')?.addEventListener(
    'submit',
    async event => {
      event.preventDefault();

      if (!activeEditQuiz) return;

      try {
        await api(
          `/studio/api/instructor/quizzes/${encodeURIComponent(activeEditQuiz)}`,
          {
            method: 'PUT',
            headers: {
              'Content-Type': 'application/json'
            },
            body: JSON.stringify({
              title: el('quiz-edit-title').value,
              questions: JSON.parse(
                el('quiz-edit-json').value
              )
            })
          }
        );

        el('quiz-edit-form').hidden = true;
        activeEditQuiz = null;
        quizGradesLoaded = false;

        message('퀴즈 수정 완료');

        await loadQuizAdmin();

      } catch (err) {
        message(err.message);
      }
    }
  );


  // 수동 퀴즈 생성
  el('quiz-create-form')?.addEventListener('submit', async event => {
    event.preventDefault();

    const form = el('quiz-create-form');
    const data = new FormData(form);
    const button = form.querySelector('button[type="submit"]');

    if (button) button.disabled = true;

    try {
      const title = String(data.get('title') || '').trim();
      const videoId = String(data.get('video_id') || '').trim();
      const questions = JSON.parse(data.get('questions') || '[]');

      if (!title || !Array.isArray(questions) || !questions.length) {
        throw new Error('퀴즈 제목과 문항을 입력하세요.');
      }

      await api('/studio/api/quizzes', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          title,
          video_id: videoId || null,
          questions
        })
      });

      form.reset();
      quizAdminLoaded = false;
      quizGradesLoaded = false;

      await loadQuizAdmin();
      message('퀴즈 저장 완료');

    } catch (err) {
      message(err.message);
    } finally {
      if (button) button.disabled = false;
    }
  });

  function loadQuizAdmin() {
    if (!teacher) return Promise.resolve();

    if (!quizAdminRequest) {
      el('quizadmin-panel').setAttribute(
        'aria-busy',
        'true'
      );

      if (!quizAdminLoaded) {
        el('quiz-admin-list').replaceChildren(
          node(
            'p',
            '퀴즈를 불러오는 중입니다.',
            'empty-state'
          )
        );
      }

      quizAdminRequest = fetchQuizAdmin()
        .catch(error => {
          if (!quizAdminLoaded) {
            el('quiz-admin-list').replaceChildren(
              node(
                'p',
                '퀴즈를 불러오지 못했습니다. 새로고침을 눌러 다시 시도해 주세요.',
                'empty-state'
              )
            );
          }

          throw error;
        })
        .finally(() => {
          quizAdminRequest = null;

          el('quizadmin-panel').setAttribute(
            'aria-busy',
            'false'
          );

          requestResize();
        });
    }

    return quizAdminRequest;
  }

  async function fetchQuizAdmin() {
    const [all, options] = await Promise.all([
      api('/studio/api/quizzes'),
      api('/studio/api/quiz-module-options')
    ]);

    const select = el('quiz-module-video');

    if (select) {
      const chosen = select.value;

      select.replaceChildren(
        new Option('독립 퀴즈로 등록', '')
      );

      for (const video of (options.videos || [])) {
        select.add(
          new Option(video.title, video.id)
        );
      }

      if (
        [...select.options].some(
          o => o.value === chosen
        )
      ) {
        select.value = chosen;
      }
    }

    const host = el('quiz-admin-list');
    host.replaceChildren();

    if (!all.quizzes.length) {
      host.append(
        node(
          'p',
          '등록된 퀴즈가 없습니다.',
          'empty-state'
        )
      );
    }

    for (const q of all.quizzes) {
      const row = node(
        'article',
        null,
        'history-card quiz-admin-card'
      );

      const copy = node(
        'div',
        null,
        'quiz-admin-copy'
      );

      const title = node(
        'strong',
        q.title,
        'quiz-admin-title'
      );

      title.title = q.title;

      const connections = node(
        'div',
        null,
        'quiz-admin-connections'
      );

      if (q.linked_count) {
        connections.append(
          node(
            'span',
            `Canvas 과제 연결 ${q.linked_count}건`
          )
        );
      }

      connections.append(
        node(
          'span',
          q.lineitem_url
            ? 'Canvas 성적부 연결됨'
            : 'Canvas 성적 항목은 응시 시 AGS로 자동 연결'
        )
      );

      copy.append(
        title,
        node(
          'span',
          `${q.question_count}문항`,
          'quiz-admin-meta'
        ),
        connections
      );

      const actions = node(
        'div',
        null,
        'quiz-admin-actions'
      );

      const edit = node(
        'button',
        '수정',
        'secondary'
      );

      edit.type = 'button';

      edit.addEventListener('click', () => {
        activeEditQuiz = q.id;

        el('quiz-edit-title').value = q.title;
        el('quiz-edit-json').value =
          JSON.stringify(q.questions, null, 2);

        el('quiz-edit-form').hidden = false;

        requestResize();
      });

      const remove = node(
        'button',
        '삭제',
        'danger'
      );

      remove.type = 'button';

      remove.addEventListener('click', async () => {
        if (
          !confirm(
            '이 퀴즈를 삭제할까요? 응시 기록이 있거나 Canvas 성적부에 연결된 경우 삭제되지 않습니다.'
          )
        ) return;

        try {
          await api(
            `/studio/api/instructor/quizzes/${encodeURIComponent(q.id)}`,
            { method: 'DELETE' }
          );

          quizGradesLoaded = false;

          await loadQuizAdmin();

        } catch (err) {
          message(err.message);
        }
      });

      const resync = node(
        'button',
        'Canvas 점수 재전송',
        'quiet-button'
      );

      resync.type = 'button';

      resync.addEventListener('click', async () => {
        if (
          !confirm(
            '이 퀴즈에서 모듈 연결이 확정된 점수만 Canvas로 다시 전송할까요?'
          )
        ) return;

        resync.disabled = true;

        try {
          const result = await api(
            `/studio/api/instructor/quizzes/${encodeURIComponent(q.id)}/resync`,
            { method: 'POST' }
          );

          message(
            `점수 전송 완료 ${result.synced}건 · 미전송 ${result.failed_or_pending}건`
          );

          quizGradesLoaded = false;

          await loadQuizAdmin();

        } catch (err) {
          message(err.message);

        } finally {
          resync.disabled = false;
        }
      });

      actions.append(edit, remove, resync);
      row.append(copy, actions);
      host.append(row);
    }

    quizAdminLoaded = true;
    requestResize();
  }

  // 성적 조회
  function gradeTableState(value) {
    const row = node('tr');
    const cell = node(
      'td',
      value,
      'quiz-grades-empty'
    );

    cell.colSpan = 6;
    row.append(cell);

    el('quiz-grade-rows').replaceChildren(row);
  }

  function loadQuizGrades() {
    if (!teacher) return Promise.resolve();

    if (!quizGradesRequest) {
      el('grades-panel').setAttribute(
        'aria-busy',
        'true'
      );

      if (!quizGradesLoaded) {
        gradeTableState(
          '성적 기록을 불러오는 중입니다.'
        );
      }

      quizGradesRequest = fetchQuizGrades()
        .catch(error => {
          if (!quizGradesLoaded) {
            gradeTableState(
              '성적 기록을 불러오지 못했습니다. 새로고침을 눌러 다시 시도해 주세요.'
            );

            [
              'quiz-grade-total',
              'quiz-grade-submitted',
              'quiz-grade-pending'
            ].forEach(id => {
              el(id).textContent = '—';
            });
          }

          throw error;
        })
        .finally(() => {
          quizGradesRequest = null;

          el('grades-panel').setAttribute(
            'aria-busy',
            'false'
          );

          requestResize();
        });
    }

    return quizGradesRequest;
  }
  // 기존 fetchQuizGrades() 함수 전체 교체
  async function fetchQuizGrades() {
    const table = el('quiz-grade-rows');
    const legacyPanel = el('legacy-reconcile-panel');
    const legacyList = el('legacy-reconcile-list');

    legacyPanel.hidden = true;
    legacyList.replaceChildren();

    if (!resourceLinkId) {
      gradeTableState('Resource Link ID가 없어 성적을 표시하지 않습니다.');
      el('quiz-grade-total').textContent = '0건';
      el('quiz-grade-submitted').textContent = '0건';
      el('quiz-grade-pending').textContent = '0건';

      quizGradesLoaded = true;
      requestResize();
      return;
    }

    const response = await api('/studio/api/instructor/grades');

    // 현재 Canvas LTI Resource Link에 해당하는 성적만 필터링
    const scopedGrades = (
      Array.isArray(response.grades) ? response.grades : []
    ).filter(
      grade =>
        grade &&
        grade.resource_link_id === resourceLinkId
    );

    table.replaceChildren();

    if (!scopedGrades.length) {
      gradeTableState(
        '현재 Canvas 퀴즈 링크에 해당하는 성적 기록이 없습니다.'
      );
    }

    for (const grade of scopedGrades) {
      const tr = node('tr');

      [
        grade.student,
        grade.title,
        `${grade.module_title || grade.title} (${grade.resource_link_id.slice(0, 8)}…)`,
        grade.status,
        grade.score == null ? '—' : `${grade.score}점`,
        grade.graded_at || '—'
      ].forEach((value, index) => {
        const cell = node('td', value);

        if (index === 1) {
          cell.className = 'quiz-grades-title';
        }

        if (index === 2) {
          cell.className = 'quiz-grades-module';
          cell.title = grade.resource_link_id;
        }

        if (index === 4) {
          cell.className = 'quiz-grades-score';
        }

        tr.append(cell);
      });

      table.append(tr);
    }

    const submitted = scopedGrades.filter(
      grade =>
        typeof grade.status === 'string' &&
        grade.status.startsWith('응시 완료')
    ).length;

    el('quiz-grade-total').textContent =
      `${scopedGrades.length}건`;

    el('quiz-grade-submitted').textContent =
      `${submitted}건`;

    el('quiz-grade-pending').textContent =
      `${scopedGrades.length - submitted}건`;


    // 과거 퀴즈 응시 기록: 교수자가 Canvas 모듈을 명시적으로 선택
    const legacyResponse = await api(
      '/studio/api/instructor/quizzes/legacy-unassigned'
    );
    const unassigned = Array.isArray(legacyResponse.attempts)
      ? legacyResponse.attempts : [];

    legacyPanel.hidden = unassigned.length === 0;

    for (const attempt of unassigned) {
      const row = node('div', null, 'legacy-reconcile-row');
      const select = node('select');
      select.add(new Option('모듈 선택', ''));

      for (const module of (attempt.modules || [])) {
        select.add(new Option(
          module.module_title || module.resource_link_id,
          module.resource_link_id
        ));
      }

      const button = node('button', '모듈 연결', 'secondary');
      button.type = 'button';
      button.addEventListener('click', async () => {
        if (!select.value) {
          message('연결할 모듈을 선택하세요.');
          return;
        }
        button.disabled = true;
        try {
          await api('/studio/api/instructor/quizzes/legacy-reconcile', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
              quiz_id: attempt.quiz_id,
              platform_subject: attempt.platform_subject,
              resource_link_id: select.value
            })
          });
          await fetchQuizGrades();
        } catch (err) {
          message(err.message);
        } finally {
          button.disabled = false;
        }
      });

      row.append(
        node('span', attempt.student_name || '이름 미제공'),
        node('span', attempt.quiz_title || '퀴즈'),
        select,
        button
      );
      legacyList.append(row);
    }

    quizGradesLoaded = true;
    requestResize();
  }
  

  // Canvas 학생 명단 동기화
  el('sync-quiz-roster')?.addEventListener('click', async () => {
    const button = el('sync-quiz-roster');
    button.disabled = true;

    try {
      await api('/studio/api/instructor/roster-sync', {
        method: 'POST'
      });

      quizGradesLoaded = false;
      await loadQuizGrades();

      message('Canvas 학생 명단 동기화 완료');
    } catch (err) {
      message(err.message);
    } finally {
      button.disabled = false;
    }
  });

  // 외부 업로드 API 토큰 관리
  async function loadKeys() {
    const result = await api('/studio/api/keys');

    const host = el('key-list');
    host.replaceChildren();

    for (const key of result.keys) {
      const row = node(
        'div',
        null,
        'key-row'
      );

      row.append(
        node(
          'span',
          `${key.label} (${key.created_at})`
        )
      );

      const del = node(
        'button',
        '폐기',
        'danger'
      );

      del.type = 'button';

      del.addEventListener('click', async () => {
        if (
          !confirm(
            '이 업로드 토큰을 폐기할까요?'
          )
        ) return;

        try {
          await api(
            `/studio/api/keys/${encodeURIComponent(key.id)}`,
            { method: 'DELETE' }
          );

          await loadKeys();

        } catch (err) {
          message(err.message);
        }
      });

      row.append(del);
      host.append(row);
    }

    requestResize();
  }

  // 영상 직접 업로드
  // AI 영상 생성 관련 코드는 제거됨
  if (teacher && mode === 'video') {
    el('context-id').value = context;

    const materialForm = el('material-upload-form');

    if (materialForm) {
      materialForm.addEventListener(
        'submit',
        async event => {
          event.preventDefault();

          const videoId = currentVideo;

          if (!videoId) return;

          const button = materialForm.querySelector(
            'button[type="submit"]'
          );

          button.disabled = true;

          message('수업자료 업로드 중...');

          try {
            await api(
              `/studio/api/videos/${encodeURIComponent(videoId)}/materials`,
              {
                method: 'POST',
                body: new FormData(materialForm)
              }
            );

            if (currentVideo === videoId)
              await loadMaterials(videoId);

            message('수업자료를 추가했습니다.');

          } catch (err) {
            message(err.message);

          } finally {
            button.disabled = false;
          }
        }
      );
    }

    el('upload-form').addEventListener(
      'submit',
      async event => {
        event.preventDefault();

        message(
          '영상 · 수업자료 업로드 중...'
        );

        const button = el('upload-form')
          .querySelector('button[type="submit"]');

        button.disabled = true;

        try {
          await api(
            '/studio/api/videos',
            {
              method: 'POST',
              body: new FormData(
                el('upload-form')
              )
            }
          );

          el('upload-form').reset();

          message(
            '영상 · 수업자료 업로드 완료. 강의 영상 탭에서 확인할 수 있습니다.'
          );

          await loadVideos();

        } catch (err) {
          message(err.message);

        } finally {
          button.disabled = false;
        }
      }
    );

    el('issue-key').addEventListener(
      'click',
      async () => {
        try {
          const result = await api(
            '/studio/api/keys',
            {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json'
              },
              body: JSON.stringify({
                label: '외부 영상 업로드'
              })
            }
          );

          el('api-token').value = result.token;
          el('new-key').hidden = false;

          await loadKeys();

        } catch (err) {
          message(err.message);
        }
      }
    );

    el('copy-key').addEventListener(
      'click',
      async () => {
        try {
          await navigator.clipboard.writeText(
            el('api-token').value
          );

          message('토큰 복사 완료');

        } catch (_) {
          el('api-token').select();
          message('선택된 토큰을 복사하세요.');
        }
      }
    );

    loadKeys().catch(
      err => message(err.message)
    );
  }

  // Canvas 모듈 영상 연결
  if (
    moduleVideo &&
    teacher &&
    el('video-module-bind-form')
  ) {
    el('video-module-bind-form').addEventListener(
      'submit',
      async event => {
        event.preventDefault();

        const form = el('video-module-bind-form');

        const button = form.querySelector(
          'button[type="submit"]'
        );

        button.disabled = true;

        try {
          const videoIds = [
            ...form.querySelectorAll(
              'input[name="module_video_id"]:checked'
            )
          ].map(input => input.value);

          if (!videoIds.length)
            throw new Error(
              '최소 하나의 영상을 선택하세요.'
            );

          await api(
            '/studio/api/instructor/module-video-bind',
            {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json'
              },
              body: JSON.stringify({
                video_ids: videoIds
              })
            }
          );

          await loadVideos();

          message(
            `이 Canvas 모듈에 영상 ${videoIds.length}개가 연결됐습니다.`
          );

        } catch (err) {
          message(err.message);

        } finally {
          button.disabled = false;
        }
      }
    );
  }

  // 초기 화면
  if (launchQuiz) {
    root.classList.add('quiz-only');

    if (!teacher) {
      root.querySelector('.tabs').hidden = true;

      root.querySelectorAll('.tab-panel').forEach(
        panel => {
          panel.hidden =
            panel.id !== 'quiz-panel';
        }
      );

    } else {
      selectTab('quiz');
    }

    loadQuizzes().catch(
      err => message(err.message)
    );

  } else {
    if (mode === 'quiz') {
      selectTab('quiz');
    } else {
      loadVideos().catch(
        err => message(err.message)
      );
    }
  }

  requestResize();
})();
