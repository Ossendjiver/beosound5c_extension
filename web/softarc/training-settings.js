const form = document.querySelector('#settings');
const status = document.querySelector('#status');
const save = form.querySelector('[type=submit]');
const races = document.querySelector('#races');
const add = document.querySelector('#add');
const roles = ['B', 'A', 'H'];
const sports = ['swimming', 'cycling', 'running'];
let saved;
let adjustment;
const easier = document.querySelector('#easier');
const harder = document.querySelector('#harder');
function setIntensity(percent) {
    adjustment = Math.min(4, Math.max(-4, percent));
    document.querySelector('#intensity').textContent = adjustment === 0 ? ' Standard ' : ` ${adjustment > 0 ? '+' : ''}${adjustment}% speed `;
    easier.disabled = adjustment <= -4;
    harder.disabled = adjustment >= 4;
}
easier.onclick = () => setIntensity(adjustment - 2);
harder.onclick = () => setIntensity(adjustment + 2);

function addRace(key, race = {}) {
    const row = document.querySelector('#race').content.firstElementChild.cloneNode(true);
    row.dataset.key = key;
    row.querySelector('[data-role]').value = roles.includes(key) ? key : '';
    for (const input of row.querySelectorAll('[data-field]')) {
        input.value = race[input.dataset.field] || '';
    }
    for (const input of row.querySelectorAll('[data-goal]')) {
        const sport = input.dataset.goal;
        const target = race.goals?.[sport];
        if (target != null) input.value = sport === 'cycling' ? target : pace(target);
    }
    row.querySelector('[data-remove]').onclick = () => row.remove();
    races.append(row);
}

const pace = seconds => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
function speed(sport, value) {
    if (sport === 'cycling') return Number(value);
    if (!/^\d+:[0-5]\d$/.test(value)) throw new Error('Enter swim and run paces as mm:ss.');
    const [minutes, seconds] = value.split(':').map(Number);
    return minutes * 60 + seconds;
}

function render(settings) {
    saved = settings;
    form.elements.training_mode.value = settings.training_mode;
    setIntensity(settings.week_adjustment.percent);
    for (const [prefix, group] of [['goal', settings.training_goals], ['base', settings.training_speeds]]) {
        for (const sport of sports) {
            form.elements[`${prefix}-${sport}`].value = sport === 'cycling' ? group[sport] : pace(group[sport]);
        }
    }
    for (const [key, value] of Object.entries(settings.load_adjustment)) form.elements[key].value = value;
    for (const key of ['pool_length_m', 'recovery_days', 'weekday_times', 'weekend_times']) {
        form.elements[key].value = Array.isArray(settings[key]) ? settings[key].join(', ') : settings[key];
    }
    form.elements.friday.value = (settings.morning_sessions['4'] || settings.weekday_times).join(', ');
    form.elements.saturday.value = (settings.morning_sessions['5'] || settings.weekend_times).join(', ');
    races.replaceChildren();
    for (const [key, race] of Object.entries(settings.races).sort((a, b) => a[1].date.localeCompare(b[1].date))) {
        addRace(key, race);
    }
}

function collect() {
    const value = name => form.elements[name].value.trim();
    const times = name => value(name).split(',').map(item => item.trim()).filter(Boolean);
    const speeds = prefix => Object.fromEntries(sports.map(sport => [sport, speed(sport, value(`${prefix}-${sport}`))]));
    const events = {};
    for (const row of races.children) {
        const key = row.querySelector('[data-role]').value || (roles.includes(row.dataset.key)
            ? newRaceId() : row.dataset.key);
        if (key in events) throw new Error('Choose each race role only once.');
        const race = Object.fromEntries([...row.querySelectorAll('[data-field]')].map(input => [input.dataset.field, input.value.trim()]));
        race.goals = Object.fromEntries([...row.querySelectorAll('[data-goal]')]
            .filter(input => input.value.trim())
            .map(input => [input.dataset.goal, speed(input.dataset.goal, input.value.trim())]));
        const old = saved.races[row.dataset.key];
        race.calendar_match = old?.name === race.name ? old.calendar_match
            : race.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        events[key] = race;
    }
    return {
        training_mode: value('training_mode'),
        week_adjustment: {week: saved.week_adjustment.week, percent: adjustment},
        races: events, training_goals: speeds('goal'), training_speeds: speeds('base'),
        load_adjustment: {over_plan_percent: Number(value('over_plan_percent')), high_recovery_hours: Number(value('high_recovery_hours'))},
        pool_length_m: Number(value('pool_length_m')), recovery_days: Number(value('recovery_days')),
        weekday_times: times('weekday_times'), weekend_times: times('weekend_times'),
        morning_sessions: {...saved.morning_sessions, 4: times('friday'), 5: times('saturday')},
    };
}

const newRaceId = () => `event-${crypto.randomUUID().slice(0, 8)}`;
add.onclick = () => addRace(newRaceId());
add.disabled = true;

async function load() {
    const response = await fetch('/training-settings.json');
    if (!response.ok) throw new Error('Open this page on the BS5C or through an SSH tunnel.');
    render(await response.json());
    status.textContent = '';
    add.disabled = save.disabled = false;
}

form.onsubmit = async event => {
    event.preventDefault();
    save.disabled = true;
    try {
        const response = await fetch('/training-settings.json', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(collect()),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not save settings.');
        render(result);
        status.textContent = 'Saved. The next sync will apply your changes.';
    } catch (error) {
        status.textContent = error.message;
    } finally {
        save.disabled = false;
    }
};
load().catch(error => { status.textContent = error.message; });
