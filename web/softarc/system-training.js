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
    let timer, request, lastSuccess;

    function render(data) {
        const tz = data.timezone;
        const message = byId('message');
        message.hidden = true;
        byId('dashboard').hidden = false;
        byId('week').textContent = data.week_number > 0 ? `Week ${data.week_number}` : 'This week';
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
        byId('next').textContent = next ? `${when} · ${sports[next.sport][0]} · ${next.title}` : 'No upcoming workout';
        const updated = new Date(data.updated);
        const clock = format(updated, tz, { hour: 'numeric', minute: '2-digit' });
        byId('updated').textContent = Date.now() - updated > 2 * 3600e3 ? `Last sync ${shortDate(data.updated.slice(0, 10))}, ${clock}` : `Synced ${clock}`;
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
            render(await response.json());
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
    };
})();
