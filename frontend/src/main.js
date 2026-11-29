import './style.css';

document.querySelector('#release').textContent = `Версия ${import.meta.env.VITE_APP_VERSION || 'local'}`;

const form = document.querySelector('#note-form');
const button = document.querySelector('#save-button');
const formMessage = document.querySelector('#form-message');
const listMessage = document.querySelector('#list-message');
const notesElement = document.querySelector('#notes');
const healthElement = document.querySelector('#health');

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, signal: AbortSignal.timeout(10000) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Сервис временно недоступен. Попробуйте позже.');
  return data;
}

async function checkHealth() {
  try {
    const value = await api('/health');
    if (!value.db || value.status !== 'ok') throw new Error('Database unavailable');
    healthElement.textContent = 'Все системы работают · База данных подключена';
    healthElement.className = 'health ready';
  } catch {
    healthElement.textContent = 'Нет подключения к сервису или базе данных';
    healthElement.className = 'health offline';
  }
}

async function loadNotes() {
  listMessage.textContent = 'Загружаем…';
  try {
    const notes = await api('/api/notes');
    if (!Array.isArray(notes)) throw new Error('Не удалось прочитать список заметок.');
    notesElement.replaceChildren();
    document.querySelector('#note-count').textContent = String(notes.length);
    if (notes.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'empty-state';
      empty.textContent = 'Пока здесь чистый лист. Ваша первая заметка появится рядом.';
      notesElement.append(empty);
    }
    for (const note of [...notes].reverse()) {
      const card = document.createElement('article');
      card.className = 'note';
      const number = document.createElement('span');
      number.className = 'note-number';
      number.textContent = `ЗАМЕТКА / ${String(note.id).padStart(3, '0')}`;
      const title = document.createElement('h3');
      title.textContent = note.title;
      const body = document.createElement('p');
      body.textContent = note.body;
      card.append(number, title, body);
      notesElement.append(card);
    }
    listMessage.textContent = '';
  } catch (error) {
    listMessage.textContent = error.message;
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const data = new FormData(form);
  button.disabled = true;
  formMessage.textContent = '';
  try {
    await api('/api/notes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: data.get('title').trim(), body: data.get('body') }),
    });
    form.reset();
    formMessage.textContent = 'Заметка сохранена.';
    await loadNotes();
    await checkHealth();
  } catch (error) {
    formMessage.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

document.querySelector('#refresh').addEventListener('click', () => { void loadNotes(); void checkHealth(); });
void loadNotes();
void checkHealth();
setInterval(checkHealth, 15000);
