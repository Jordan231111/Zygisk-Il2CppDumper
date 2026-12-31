'use strict';
const form = document.getElementById('filters');
const message = document.getElementById('message');
const body = document.getElementById('results');
const previous = document.getElementById('previous');
const next = document.getElementById('next');
let offset = 0, matched = 0, request = 0;
async function api(path, parameters = {}) {
  const response = await fetch(path + '?' + new URLSearchParams(parameters), {cache: 'no-store'});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Could not read report');
  return data;
}
async function detail(id) {
  try {
    const data = await api('api/record', {id});
    document.getElementById('selected-name').textContent = data.name || 'Unnamed declaration';
    document.getElementById('selected-kind').textContent = data.kind + (data.reason ? ' · ' + data.reason : '');
    document.getElementById('declaration').textContent = data.csharp || 'No C# presentation is available for this record.';
    document.getElementById('record').textContent = JSON.stringify(data, null, 2);
  } catch (error) { message.textContent = error.message; }
}
async function search(reset = false) {
  if (reset) offset = 0;
  const current = ++request;
  const parameters = Object.fromEntries([...new FormData(form)].filter(([, value]) => value !== ''));
  parameters.offset = offset; parameters.limit = 50;
  message.textContent = 'Searching…';
  try {
    const data = await api('api/search', parameters);
    if (current !== request) return;
    matched = data.matched; body.replaceChildren();
    for (const row of data.items) {
      const tr = document.createElement('tr');
      const kind = document.createElement('td'); kind.textContent = row.kind;
      const name = document.createElement('td');
      const button = document.createElement('button'); button.type = 'button';
      button.textContent = (row.name || '(unnamed)') + (row.truncated ? '…' : '');
      button.addEventListener('click', () => detail(row.id)); name.append(button);
      const namespace = document.createElement('td'); namespace.textContent = row.namespace || '—';
      tr.append(kind, name, namespace); body.append(tr);
    }
    document.querySelector('.scroll').scrollTop = 0;
    document.getElementById('count').textContent = matched.toLocaleString() + ' matching records';
    message.textContent = matched ? 'Showing ' + (offset + 1) + '–' + (offset + data.items.length) + ' of ' + matched.toLocaleString() : 'No records match these filters.';
    previous.disabled = offset === 0; next.disabled = offset + 50 >= matched;
  } catch (error) { if (current === request) message.textContent = error.message; }
}
form.addEventListener('submit', event => {event.preventDefault(); search(true);});
previous.addEventListener('click', () => {offset = Math.max(0, offset - 50); search();});
next.addEventListener('click', () => {offset += 50; search();});
api('api/summary').then(data => {
  document.getElementById('quality').textContent = data.status.replaceAll('-', ' ') + ' · ' + data.counts.classes.toLocaleString() + (data.counts.classes === 1 ? ' type · ' : ' types · ') + data.integrity;
}).catch(error => {message.textContent = error.message;});
search();
