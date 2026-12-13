(() => {
    const byId = id => document.getElementById(`training-${id}`);
    const sports = { swimming: ['Swim', '#60d9f4'], cycling: ['Bike', '#b8df77'], running: ['Run', '#ffa887'] };
    const distances = [
        ['sprint', 'Sprint', '750 m / 20 km / 5 km', '5K'],
        ['olympic', 'Olympic', '1.5 km / 40 km / 10 km', '10K'],
        ['half', 'Half Ironman', '1.9 km / 90 km / 21.1 km', 'Half marathon'],
    ];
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
    let selectedDistance = 0, selectedLevelPage = 0;
    const trainingLinks = [
        ['estimates', 'Training estimates', 'Sprint · Olympic · Half Ironman'],
        ['level', 'Training level', '2026 peak vs current'],
    ];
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
        byId('target').textContent = data.completed
            && data.completed_planned_minutes != null
            ? `Done ${elapsed(data.completed_active_minutes)} / ${elapsed(data.completed_planned_minutes)} · Week plan ${elapsed(data.planned_minutes)}`
            : `Week plan ${elapsed(data.planned_minutes)}`;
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
    const dayMs = 86400000;
    const dayTime = value => Date.parse(`${value}T00:00:00Z`);
    const timeLabel = (seconds, precise = false) => {
        if (seconds == null) return '—';
        if (!precise) seconds = 60 * Math.round(seconds / 60);
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);
        const mins = String(minutes).padStart(hours ? 2 : 1, '0');
        return `${hours ? `${hours}:` : ''}${mins}${precise ? `:${String(seconds % 60).padStart(2, '0')}` : hours ? '' : 'm'}`;
    };

    function drawTrend(canvas, points) {
        if (!canvas.isConnected) return;
        const width = canvas.clientWidth, height = canvas.clientHeight;
        if (!width || !height) return;
        const density = window.devicePixelRatio || 1;
        canvas.width = width * density;
        canvas.height = height * density;
        const ctx = canvas.getContext('2d');
        ctx.scale(density, density);
        ctx.font = '11px system-ui, sans-serif';
        const left = 45, right = width - 20, top = 11, bottom = height - 26;
        const timed = points.filter(p => p.value?.total != null);
        const times = timed.map(p => p.value.total);
        const max = Math.max(...times), min = Math.min(...times);
        const step = [60, 120, 300, 600, 900, 1800, 3600].find(s => (max - min) / s <= 3) || 7200;
        const low = Math.max(0, Math.floor((min - step * .45) / step) * step);
        const high = Math.ceil((max + step * .45) / step) * step;
        const first = dayTime(points[0].date), last = dayTime(points.at(-1).date);
        const x = stamp => first === last ? (left + right) / 2 : left + (right - left) * (stamp - first) / (last - first);
        const y = value => bottom - (bottom - top) * (value - low) / (high - low);
        for (let value = low; value <= high; value += step) {
            ctx.strokeStyle = '#2a4051';
            ctx.beginPath();
            ctx.moveTo(left, y(value));
            ctx.lineTo(right, y(value));
            ctx.stroke();
            ctx.textAlign = 'right'; ctx.textBaseline = 'middle'; ctx.fillStyle = '#a1b5c6';
            ctx.fillText(timeLabel(value), left - 7, y(value));
        }
        const ticks = first === last ? 1 : Math.min(4, Math.round((last - first) / dayMs) + 1);
        for (let i = 0; i < ticks; i++) {
            const stamp = ticks === 1 ? first : first + Math.round((last - first) / dayMs * i / (ticks - 1)) * dayMs;
            ctx.textAlign = ticks === 1 ? 'center' : i === 0 ? 'left' : i === ticks - 1 ? 'right' : 'center';
            ctx.textBaseline = 'top'; ctx.fillStyle = '#a1b5c6';
            ctx.fillText(format(stamp, 'UTC', {day: 'numeric', month: 'short'}), x(stamp), bottom + 8);
        }
        ctx.strokeStyle = '#59d9f4'; ctx.lineWidth = 2;
        let prev;
        for (const point of points) {
            const pos = point.value?.total == null ? null : [x(dayTime(point.date)), y(point.value.total)];
            if (prev && pos && dayTime(point.date) - dayTime(prev.date) === dayMs) {
                ctx.beginPath(); ctx.moveTo(...prev.pos); ctx.lineTo(...pos); ctx.stroke();
            }
            if (pos) {
                ctx.fillStyle = '#59d9f4';
                ctx.beginPath(); ctx.arc(...pos, point === timed.at(-1) ? 4.5 : 1.6, 0, 2 * Math.PI); ctx.fill();
            }
            prev = pos ? {date: point.date, pos} : null;
        }
    }

    function renderEstimates(body, data) {
        const [key, label, lengths, runLabel] = distances[selectedDistance];
        const cutoff = dayTime(data.week_start) + 6 * dayMs;
        const points = (snapshot.race_estimates || []).filter(p => dayTime(p.date) <= cutoff)
            .map(p => ({date: p.date, value: p.formats[key]}));
        const latest = points.at(-1);
        const estimate = latest?.value;
        const pane = add(body, 'div');
        pane.className = 'training-estimates';
        const tabs = add(pane, 'div');
        tabs.className = 'training-distance-tabs';
        distances.forEach((entry, index) => {
            const button = add(tabs, 'button', entry[1]);
            button.type = 'button';
            button.setAttribute('aria-pressed', String(index === selectedDistance));
            button.addEventListener('click', () => { selectedDistance = index; render(); });
        });
        const chart = add(pane, 'section');
        chart.className = 'training-card training-estimate-chart';
        const summary = add(chart, 'div');
        summary.className = 'training-estimate-summary';
        const time = add(summary, 'div');
        add(time, 'span', 'Estimated finish').className = 'training-label';
        add(time, 'strong', timeLabel(estimate?.total));
        const context = add(summary, 'div');
        add(context, 'span', lengths);
        if (latest) add(context, 'small', `As of ${shortDate(latest.date)}`);
        if (estimate?.total != null) add(chart, 'p', `${timeLabel(estimate.low)}–${timeLabel(estimate.high)} planning range`).className = 'training-estimate-range';
        if (points.some(p => p.value?.total != null)) {
            const canvas = add(chart, 'canvas');
            canvas.setAttribute('role', 'img');
            canvas.setAttribute('aria-label', `${label} estimated finish times by day`);
            requestAnimationFrame(() => drawTrend(canvas, points));
        } else {
            const missing = estimate && Object.entries(estimate.legs).filter(([, value]) => value == null).map(([name]) => name);
            add(chart, 'p', missing?.length ? `Waiting for Garmin ${missing.join(', ')} data.` : 'No estimates recorded for this week yet.').className = 'training-estimate-empty';
        }
        if (!estimate) return;
        const splits = add(pane, 'div');
        splits.className = 'training-estimate-splits';
        const details = [
            ['swim', 'Swim', estimate.swim_input?.source === 'pool' ? 'Pool pace' : 'Open water', '#60d9f4'],
            ['t1', 'T1', 'Transition', '#a1b5c6'],
            ['bike', 'Bike', 'Road rides', '#b8df77'],
            ['t2', 'T2', 'Transition', '#a1b5c6'],
            ['run', 'Run', `Garmin ${runLabel}`, '#ffa887'],
        ];
        for (const [leg, title, source, color] of details) {
            const card = add(splits, 'div');
            card.className = 'training-card';
            add(card, 'span', title).className = 'training-label';
            card.style.setProperty('--muted', color);
            add(card, 'strong', timeLabel(estimate.legs[leg], true));
            add(card, 'small', estimate.legs[leg] == null ? 'No data' : source);
        }
        const evidence = [estimate.garmin_run && `Garmin ${runLabel} ${timeLabel(estimate.garmin_run, true)}`,
            estimate.swim_input && `Swim ${shortDate(estimate.swim_input.last)}`,
            estimate.bike_input && `Ride ${shortDate(estimate.bike_input.last)}`].filter(Boolean);
        const notes = add(pane, 'div');
        if (evidence.length) add(notes, 'div', evidence.join(' · ')).className = 'training-estimate-evidence';
        const fatigue = estimate.fatigue;
        if (fatigue && estimate.garmin_run) {
            const adjustment = [`Run +${fatigue.brick_pct}% off bike`,
                fatigue.brick_pairs >= 3 ? `${fatigue.brick_pairs} matched bricks` : `${fatigue.brick_pairs}/3 bricks to personalise`];
            if (fatigue.readiness != null) adjustment.push(`Readiness ${fatigue.readiness}/100`);
            if (fatigue.recovery_pct) adjustment.push(`+${fatigue.recovery_pct}% recovery adjustment`);
            else if (fatigue.readiness != null && fatigue.readiness < 50 && fatigue.recovery_pairs < 3)
                adjustment.push('Wider range for low recovery');
            add(notes, 'div', adjustment.join(' · ')).className = 'training-estimate-evidence';
        }
        const limitations = [];
        if (estimate.bike_input?.short) limitations.push(`Longest ride used ${Math.round(estimate.bike_input.longest / 1000)} km`);
        if (estimate.swim_input?.older || estimate.bike_input?.older) limitations.push('Older training data');
        if (limitations.length) add(notes, 'div', limitations.join(' · ')).className = 'training-estimate-limitations';
    }

    const levelPages = [
        ['Performance & recovery', [
            ['swim', 'Swim pace', 'Per 100 m', n => timeLabel(Math.round(n), true)],
            ['bike', 'Bike speed', 'Outdoor rides', n => `${n.toFixed(1)} km/h`],
            ['run', 'Run pace', 'Standalone runs · per km', n => timeLabel(Math.round(n), true)],
            ['brick', 'Run slowdown after bike', 'Pace vs comparable standalone runs', n => `${n > 0 ? '+' : ''}${n.toFixed(1)}%`],
            ['hrv', 'Waking HRV', 'Median overnight HRV', n => `${Math.round(n)} ms`],
            ['readiness', 'Training Readiness', 'Median waking score', n => `${Math.round(n)}/100`],
        ]],
        ['Physical stats', [
            ['mass', 'Body mass', 'Recorded weigh-ins', n => `${n.toFixed(1)} kg`],
            ['rhr', 'Resting heart rate', 'Garmin daily resting heart rate', n => `${Math.round(n)} bpm`],
            ['vo2_run', 'Running VO₂ max', 'Garmin estimate', n => `${n.toFixed(1)} ml/kg/min`],
            ['vo2_bike', 'Cycling VO₂ max', 'Garmin estimate', n => `${n.toFixed(1)} ml/kg/min`],
            ['fat', 'Body fat', 'Recorded scale readings', n => `${n.toFixed(1)}%`],
        ]],
    ];

    function renderLevel(body) {
        const level = snapshot.training_level || {};
        const pane = add(body, 'div');
        pane.className = 'training-level';
        add(pane, 'p', 'Peak before 70.3 2026 vs current').className = 'training-level-note';
        const tabs = add(pane, 'div');
        tabs.className = 'training-distance-tabs training-level-tabs';
        levelPages.forEach(([name], index) => {
            const button = add(tabs, 'button', name);
            button.type = 'button';
            button.setAttribute('aria-pressed', String(index === selectedLevelPage));
            button.addEventListener('click', () => { selectedLevelPage = index; render(); });
        });
        const chart = add(pane, 'section');
        chart.className = 'training-card training-level-chart';
        const legend = add(chart, 'div');
        legend.className = 'training-level-legend';
        for (const [className, name] of [['peak', '2026 peak'], ['current', 'Current']]) {
            const label = add(legend, 'span', name);
            label.className = `training-series-${className}`;
        }
        add(legend, 'small', 'Scale per metric');
        for (const [key, label, explanation, formatValue] of levelPages[selectedLevelPage][1]) {
            const row = add(chart, 'div');
            row.className = 'training-level-row';
            const labels = add(row, 'div');
            add(labels, 'strong', label);
            const samples = key === 'brick' && (level.peak?.brick_pairs || level.current?.brick_pairs)
                ? `Matched bricks · ${level.peak?.brick_pairs ?? 0} peak / ${level.current?.brick_pairs ?? 0} current` : explanation;
            add(labels, 'small', samples);
            const peak = level.peak?.metrics[key], current = level.current?.metrics[key];
            // Signed slowdown may run faster than the control. Draw the magnitude and keep the sign in the label.
            const scale = Math.max(1, Math.abs(peak ?? 0), Math.abs(current ?? 0)) * 1.11;
            const series = add(row, 'div');
            for (const [style, value, title] of [['peak', peak, 'Peak'], ['current', current, 'Current']]) {
                const line = add(series, 'div');
                line.className = `training-level-series training-series-${style}`;
                const track = add(line, 'div');
                if (value != null) {
                    track.className = 'training-level-track';
                    const bar = add(track, 'i');
                    bar.style.width = `${100 * Math.abs(value) / scale}%`;
                }
                const reading = value == null ? 'No reading' : formatValue(value);
                const text = add(line, 'span', reading);
                text.setAttribute('aria-label', `${title} ${reading}`);
            }
        }
        const dates = window => window && `${shortDate(window.start)}–${shortDate(window.end)}`;
        const periods = [level.peak && `Peak ${dates(level.peak)}`, level.current && `Current ${dates(level.current)}`].filter(Boolean);
        add(pane, 'p', periods.join(' · ') || 'Waiting for Garmin comparison data').className = 'training-level-note';
    }

    function openTrainingItem(index) {
        selectedItem = index;
        view = trainingLinks[index]?.[0] ?? 'detail';
        if (view === 'level') selectedLevelPage = 0;
    }

    function renderDrill(data) {
        const list = entries();
        selectedItem = Math.max(0, Math.min(list.length + trainingLinks.length - 1, selectedItem));
        byId('drill').classList.toggle('training-wheel-clear', view !== 'detail');
        const body = byId('drill-body');
        body.replaceChildren();
        const item = list[selectedItem - trainingLinks.length];
        byId('drill-title').textContent = view === 'estimates' ? 'Training estimates' : view === 'level' ? 'Training level'
            : view === 'detail' && item ? item.title : weekLabel(data);
        byId('drill-hint').textContent = view === 'estimates' ? 'WHEEL · Change distance   •   LEFT or GO · Back to workouts'
            : view === 'level' ? 'WHEEL · Change page   •   LEFT or GO · Back to workouts'
            : view === 'detail' ? 'LEFT or GO · Back to workouts   •   WHEEL · Scroll'
                : 'WHEEL · Select   •   GO · Open   •   LEFT · Week';
        if (view === 'estimates') {
            body.scrollTop = 0;
            renderEstimates(body, data);
            return;
        }
        if (view === 'level') {
            body.scrollTop = 0;
            renderLevel(body);
            return;
        }
        if (view === 'list') {
            trainingLinks.forEach(([kind, title, subtitle], index) => {
                const link = add(body, 'button');
                link.type = 'button';
                link.className = `training-workout training-workout-${kind}${selectedItem === index ? ' selected' : ''}`;
                add(link, 'strong', title);
                add(link, 'span', subtitle);
                link.addEventListener('click', () => { openTrainingItem(index); render(); });
            });
            list.forEach((entry, index) => {
                const row = add(body, 'button');
                row.type = 'button';
                const itemIndex = index + trainingLinks.length;
                row.className = `training-workout${itemIndex === selectedItem ? ' selected' : ''}${entry.state === 'Completed' ? ' training-workout-completed' : ''}`;
                add(row, 'strong', `${labelFor(entry.sport)} · ${entry.title}`);
                add(row, 'span', entry.execution === undefined ? entry.state : `${entry.state} · ${entry.execution}%`).className = 'training-workout-state';
                add(row, 'span', activityWhen(entry, data.timezone));
                if (entry.weather?.reasons.length) add(row, 'small', '☂ Weather').className = 'alert';
                row.addEventListener('click', () => { openTrainingItem(itemIndex); render(); });
            });
            body.querySelector('.selected')?.scrollIntoView({block: 'nearest'});
            return;
        }
        if (!item) return;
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
        view = view === 'list' ? 'overview' : 'list';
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
            } else if (view === 'estimates') {
                selectedDistance = (selectedDistance + delta + distances.length) % distances.length;
                render();
            } else if (view === 'level') {
                selectedLevelPage = (selectedLevelPage + delta + levelPages.length) % levelPages.length;
                render();
            } else {
                byId('drill-body').scrollTop += delta * Math.max(20, (speed || 1) * 12);
            }
        },
        go() {
            if (!snapshot) return;
            if (view !== 'overview' && view !== 'list') { back(); return; }
            if (view === 'overview') { selectedItem = 0; view = 'list'; }
            else openTrainingItem(selectedItem);
            render();
        },
        back,
    };
    byId('earlier').addEventListener('click', () => moveWeek(-1));
    byId('later').addEventListener('click', () => moveWeek(1));
    byId('back').addEventListener('click', back);
})();
