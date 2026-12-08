(() => {
    const byId = id => document.getElementById(`training-${id}`);
    const sports = { swimming: ['Swim', '#60d9f4'], cycling: ['Bike', '#b8df77'], running: ['Run', '#ffa887'] };
    const elapsed = mins => {
        const hours = Math.floor(mins / 60);
        return hours ? `${hours}h ${String(mins % 60).padStart(2, '0')}m` : `${mins}m`;
    };
    const add = (parent, tag, text) => {
        const el = document.createElement(tag);
        if (text !== undefined) el.textContent = text;
        parent.append(el);
        return el;
    };
    const format = (value, zone, options) => new Intl.DateTimeFormat('en-AU', {
        timeZone: zone, ...options,
    }).format(new Date(value));
    const shortDate = value => format(`${value}T12:00:00Z`, 'UTC', { day: 'numeric', month: 'short' });
    let timer, request, lastSuccess, snapshot, selectedWeek, selectedItem = 0, view = 'overview';
    const pages = () => snapshot?.schedule_weeks || (snapshot ? [snapshot] : []);
    const page = () => pages().find(item => item.week_start === selectedWeek) || snapshot;
    const entries = () => page()?.activities || [];
    const labelFor = sport => sports[sport]?.[0] || 'Race';
    const weekLabel = data => data.week_number > 0
        ? `Week ${data.week_number} · ${shortDate(data.week_start)}`
        : `Week of ${shortDate(data.week_start)}`;

    function render() {
        const data = page();
        if (!data) return;
        const tz = data.timezone;
        byId('message').hidden = true;
        byId('dashboard').hidden = view !== 'overview';
        byId('drill').hidden = view === 'overview';
        if (view !== 'overview') {
            renderDrill(data);
            return;
        }
        byId('week').textContent = weekLabel(data);
        const index = pages().indexOf(data);
        byId('earlier').disabled = index <= 0;
        byId('later').disabled = index >= pages().length - 1;
        byId('race').replaceChildren();
        if (data.next_race) {
            const {title, days, date} = data.next_race;
            add(byId('race'), 'span', title);
            add(byId('race'), 'small', days === 0 ? 'Race day' : `${shortDate(date)} · ${days} days`);
        }
        byId('done').textContent = `${data.completed} / ${data.required}`;
        const pct = data.required ? Math.round(100 * data.completed / data.required) : 0;
        byId('ring').style.setProperty('--progress', `${Math.min(100, pct)}%`);
        byId('time').textContent = elapsed(data.active_minutes);
        byId('target').textContent = `of ${elapsed(data.planned_minutes)} planned`;
        byId('execution').textContent = data.execution === null ? '—' : `${data.execution}%`;

        byId('sports').replaceChildren();
        for (const sport of data.sports) {
            const [label, color] = sports[sport.sport];
            const row = add(byId('sports'), 'div');
            row.className = 'training-sport';
            row.style.setProperty('--sport', color);
            add(row, 'strong', label);
            const bar = add(row, 'progress');
            bar.max = sport.required || 1;
            bar.value = sport.completed;
            bar.setAttribute('aria-label', `${label} workouts complete`);
            add(row, 'span', `${sport.completed}/${sport.required}`);
        }
        byId('bars').replaceChildren();
        const maximum = Math.max(1, ...data.weeks.map(week => week.minutes));
        for (const week of data.weeks) {
            const bar = add(byId('bars'), 'div');
            bar.className = 'training-bar';
            add(bar, 'strong', elapsed(week.minutes));
            add(bar, 'div').style.setProperty('--height', `${100 * week.minutes / maximum}%`);
            add(bar, 'span', shortDate(week.date));
        }
        const next = data.next_workout;
        const when = next && format(next.start, tz, { weekday: 'short', hour: 'numeric', minute: '2-digit' });
        byId('next').textContent = next ? `${when} · ${labelFor(next.sport)} · ${next.title}`
            : `${entries().length} activities · GO to view`;
        const alerts = entries().filter(item => item.weather?.reasons.length).length;
        const forecast = snapshot.forecast_checked;
        const updated = new Date(data.updated);
        const clock = format(updated, tz, { hour: 'numeric', minute: '2-digit' });
        const staleForecast = forecast && forecast.slice(0, 10) !== data.updated.slice(0, 10);
        byId('weather').textContent = alerts
            ? `${alerts} weather ${alerts === 1 ? 'flag' : 'flags'}${staleForecast ? ' · older forecast' : ''}`
            : !forecast || staleForecast ? 'Forecast unavailable today' : '';
        byId('updated').textContent = Date.now() - updated > 2 * 3600e3 ? `Last sync ${shortDate(data.updated.slice(0, 10))}, ${clock}` : `Synced ${clock}`;
    }

    const activityWhen = (item, tz) => item.start
        ? format(item.start, tz, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
        : shortDate(item.day);
    const distance = metres => metres >= 1000 ? `${(metres / 1000).toFixed(2)} km` : `${metres} m`;
    function renderDrill(data) {
        const list = entries();
        selectedItem = Math.max(0, Math.min(list.length - 1, selectedItem));
        const body = byId('drill-body');
        body.replaceChildren();
        const item = list[selectedItem];
        byId('drill-title').textContent = view === 'detail' && item ? item.title : weekLabel(data);
        byId('drill-hint').textContent = view === 'detail' ? 'LEFT or GO · Back to workouts   •   WHEEL · Scroll'
            : 'WHEEL · Select a workout   •   GO · Details   •   LEFT · Week';
        if (!item) {
            add(body, 'p', 'No activities in this week.');
            return;
        }
        if (view === 'list') {
            list.forEach((entry, index) => {
                const row = add(body, 'button');
                row.type = 'button';
                row.className = `training-workout${index === selectedItem ? ' selected' : ''}`;
                add(row, 'strong', `${labelFor(entry.sport)} · ${entry.title}`);
                add(row, 'span', entry.execution === undefined ? entry.state : `${entry.state} · ${entry.execution}%`);
                add(row, 'span', activityWhen(entry, data.timezone));
                if (entry.weather?.reasons.length) add(row, 'small', '☂ Weather').className = 'alert';
                row.addEventListener('click', () => { selectedItem = index; view = 'detail'; render(); });
            });
            body.querySelector('.selected')?.scrollIntoView({block: 'nearest'});
            return;
        }
        body.scrollTop = 0;
        const facts = add(body, 'div');
        facts.className = 'training-item-facts';
        add(facts, 'div', `${activityWhen(item, data.timezone)} · ${labelFor(item.sport)} · ${item.state}`);
        if (item.minutes && item.state !== 'Recorded') add(facts, 'div',
            `Target ${elapsed(item.minutes)}${item.distance ? ` · ${distance(item.distance)}` : ''}`);
        if (item.actual) {
            const a = item.actual;
            add(facts, 'div', `Garmin · ${shortDate(a.day)} · ${elapsed(a.minutes)}${a.distance ? ` · ${distance(a.distance)}` : ''}`);
        }
        if (item.execution !== undefined) add(facts, 'div', `Plan execution ${item.execution}%`);
        if (item.weather) {
            const w = item.weather;
            const lines = w.reasons.length ? w.reasons.join(' · ') : 'No weather flag for this window';
            const values = [w.rain == null ? null : `Rain ${Math.round(w.rain)}%`,
                w.gust == null ? null : `Gust ${Math.round(w.gust)} km/h`,
                w.temperature == null ? null : `${Math.round(w.temperature)}°C`].filter(Boolean).join(' · ');
            add(body, 'div', `${lines}${values ? ` • ${values}` : ''}`).className = 'training-item-weather';
        }
        if (item.details) add(body, 'div', item.details).className = 'training-item-details';
    }

    function moveWeek(delta) {
        const all = pages();
        if (!all.length) return;
        const index = all.indexOf(page());
        selectedWeek = all[Math.max(0, Math.min(all.length - 1, index + delta))].week_start;
        selectedItem = 0;
        render();
    }
    function back() {
        if (view === 'overview') return false;
        view = view === 'detail' ? 'list' : 'overview';
        render();
        return true;
    }

    async function refresh() {
        if (request) return;
        const controller = new AbortController();
        request = controller;
        try {
            const response = await fetch('/training-status.json', {cache: 'no-store', signal: controller.signal});
            if (!response.ok) {
                if (response.status === 403) throw new Error('Training metrics are available on the BS5C display.');
                throw new Error('Waiting for the training sync.');
            }
            const data = await response.json();
            if (!snapshot || selectedWeek === snapshot.week_start) selectedWeek = data.week_start;
            snapshot = data;
            render();
            lastSuccess = true;
        } catch (error) {
            if (controller.signal.aborted) return;
            if (lastSuccess) byId('updated').textContent = 'Sync status unavailable';
            else {
                byId('message').hidden = false;
                byId('message').textContent = error.message;
            }
        } finally {
            if (request === controller) request = null;
        }
    }

    window.systemTraining = {
        start() {
            if (timer) return;
            refresh();
            timer = setInterval(refresh, 30000);
        },
        stop() {
            clearInterval(timer);
            timer = null;
            request?.abort();
            request = null;
        },
        roll(direction, speed) {
            if (!snapshot) return;
            const delta = direction === 'clock' ? 1 : -1;
            if (view === 'overview') moveWeek(delta);
            else if (view === 'list') {
                selectedItem += delta;
                render();
            } else {
                byId('drill-body').scrollTop += delta * Math.max(20, (speed || 1) * 12);
            }
        },
        go() {
            if (!snapshot) return;
            if (view === 'detail') { back(); return; }
            if (view === 'overview') view = 'list';
            else if (entries().length) view = 'detail';
            render();
        },
        back,
    };
    byId('earlier').addEventListener('click', () => moveWeek(-1));
    byId('later').addEventListener('click', () => moveWeek(1));
    byId('back').addEventListener('click', back);
})();
