const byId = id => document.getElementById(id);
const csrf = document.querySelector('meta[name=csrf-token]').content;
async function api(url, options = {}) {
    const headers = new Headers(options.headers);
    if (options.method && options.method !== 'GET') headers.set('X-CSRF-Token', csrf);
    if (options.json) {
        headers.set('Content-Type', 'application/json');
        options.body = JSON.stringify(options.json);
    }
    const response = await fetch(url, { ...options, headers, cache:'no-store' });
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
        throw new Error(data?.detail || data?.error || 'Keine Antwort. Bitte versuche es erneut.');
    }
    return data;
}

function report(error) {
    const target = byId('status-message');
    target.textContent = error instanceof TypeError ? 'Verbindung unterbrochen. Bitte versuche es erneut.' : error.message;
    clearTimeout(report.timer);
    report.timer = setTimeout(() => target.textContent = '', 9000);
}

function describeMedia(input) {
    const files = Array.from(input.files);
    const videos = files.filter(f => f.type.startsWith('video/') || /\.(mov|mp4|m4v)$/i.test(f.name));
    const stills = files.length - videos.length;
    const existing = input.dataset.live === 'true';
    const remove = input.form.querySelector('.remove-motion');
    if (remove) {
        remove.hidden = !existing || !!files.length;
        if (remove.hidden) remove.querySelector('input').checked = false;
    }
    let error = '';
    if (videos.length > 1 || stills > 1) error = 'Wähle ein Foto, einen Clip oder beides zusammen.';
    if (files.reduce((sum, f) => sum + f.size, 0) >= 32 * 1024 * 1024) error = 'Bitte wähle kleinere Dateien (insgesamt unter 32 MiB).';
    input.setCustomValidity(error);
    const status = byId(input.id + '-status');
    status.textContent = error || (videos.length
        ? (stills ? 'Live Photo mit deinem Foto als Titelbild' : 'Live Photo · Das Titelbild entsteht aus dem Clip.')
        : stills ? (existing ? 'Das neue Foto ersetzt auch den bisherigen Clip.' : 'Standbild · Für Bewegung auch den Clip auswählen.')
        : '');
}

function setupForms() {
    for (const form of document.querySelectorAll('#entry-modal form, #edit-form')) {
        const media = form.elements.media;
        media.addEventListener('change', () => describeMedia(media));
        form.addEventListener('submit', async event => {
            event.preventDefault();
            const btn = form.querySelector('button[type=submit]');
            if (btn.disabled) return;
            btn.disabled = true;
            const status = byId(media.id + '-status');
            status.textContent = 'Moment wird gespeichert …';
            const data = new FormData(form);
            form.dataset.actionId ||= crypto.randomUUID();
            data.set('request_id', form.dataset.actionId);
            try {
                const saved = await api(form.action, {method:'POST', body:data});
                if (form.id !== 'edit-form') sessionStorage.removeItem('gallery_search');
                location.replace('/gallery?id=' + saved.id);
            } catch (error) {
                describeMedia(media);
                report(error);
                btn.disabled = false;
            }
        });
    }
    window.addEventListener('offline', () => report(new Error('Offline. Deine Eingaben bleiben bis zum Neuladen erhalten.')));
    window.addEventListener('pageshow', event => {
        if (event.persisted) location.reload();
    });
    const logout = byId('logout-form');
    logout.addEventListener('submit', async event => {
        event.preventDefault();
        if (!navigator.onLine) return report(new Error('Bitte stelle zum Abmelden eine Verbindung her.'));
        try {
            const registration = await navigator.serviceWorker?.getRegistration();
            const sub = await registration?.pushManager?.getSubscription();
            await sub?.unsubscribe();
        } catch { /* The server also unlinks this device. */ }
        logout.submit();
    });
}

function setupDialogs() {
    let previous;
    for (const modal of document.querySelectorAll('.modal-overlay')) {
        modal.setAttribute('role','dialog');
        modal.setAttribute('aria-modal','true');
        const title = modal.querySelector('h3');
        title.id ||= modal.id + '-title';
        modal.setAttribute('aria-labelledby',title.id);
        const close = modal.querySelector('.close-modal-btn');
        close.setAttribute('aria-label','Schließen');
        modal.inert = true;
        new MutationObserver(() => {
            const open = modal.classList.contains('is-active');
            if (open && !document.activeElement.closest('.modal-overlay')) previous = document.activeElement;
            modal.inert = !open;
            if (!open && modal.id === 'detail-modal') stopMotion();
            const active = document.querySelector('.modal-overlay.is-active');
            for (const section of document.querySelectorAll('body > header, body > main, body > nav, .floating-action-btn, #pwa-install-banner')) {
                section.inert = !!active;
            }
            if (open) {
                close.focus({preventScroll:true});
            } else if (!document.querySelector('.modal-overlay.is-active')) {
                previous?.focus({preventScroll:true});
            }
        }).observe(modal,{attributes:true,attributeFilter:['class']});
        modal.addEventListener('keydown', e => {
            if (e.key === 'Escape') close.click();
            if (e.key !== 'Tab') return;
            const controls = [...modal.querySelectorAll('button,input,textarea,select,a[href],summary,video[controls]')]
                .filter(el => !el.disabled && el.getClientRects().length);
            const first = controls[0], last = controls.at(-1);
            if (e.shiftKey && document.activeElement === first) {
                e.preventDefault(); last.focus();
            } else if (!e.shiftKey && document.activeElement === last) {
                e.preventDefault(); first.focus();
            }
        });
    }
}

// Anniversary Configuration: April 27, 2026 (Month is 0-indexed, so 3 is April)
const anniversaryDate = new Date(Date.UTC(2026, 3, 27, 16));

function formatDateForDisplay(dateStr) {
    if (!dateStr) return '';
    // Convert YYYY-MM-DD (backend format) to DD.MM.YYYY (user display format)
    if (dateStr.includes('-')) {
        const parts = dateStr.split('-');
        if (parts.length === 3) {
            return `${parts[2]}.${parts[1]}.${parts[0]}`;
        }
    }
    return dateStr;
}

function updateCounter() {
    const heroContainer = document.getElementById('hero-counter');
    if (!heroContainer) return;

    // Compare wall-clock components, keeping 23/25-hour days as calendar days.
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en-GB',{
        timeZone:window.appZone,year:'numeric',month:'numeric',day:'numeric',
        hour:'numeric',minute:'numeric',hourCycle:'h23'
    }).formatToParts(new Date()).map(({type,value}) => [type,Number(value)]));
    const now = new Date(Date.UTC(parts.year,parts.month-1,parts.day,parts.hour,parts.minute));
    if (now < anniversaryDate) return;

    let tempDate = new Date(anniversaryDate);
    let years = 0;
    let months = 0;

    while (true) {
        let nextYear = new Date(tempDate);
        nextYear.setUTCFullYear(nextYear.getUTCFullYear() + 1);
        if (nextYear <= now) { years++; tempDate = nextYear; } else { break; }
    }
    while (true) {
        let nextMonth = new Date(tempDate);
        nextMonth.setUTCMonth(nextMonth.getUTCMonth() + 1);
        if (nextMonth <= now) { months++; tempDate = nextMonth; } else { break; }
    }

    const oneDay = 24 * 60 * 60 * 1000;
    let totalDays = Math.floor((now - tempDate) / oneDay);
    
    let weeks = Math.floor(totalDays / 7);
    let days = totalDays % 7;

    let remMs = (now - tempDate) % oneDay;
    let hours = Math.floor(remMs / (60 * 60 * 1000));
    let minutes = Math.floor((remMs % (60 * 60 * 1000)) / (60 * 1000));

    const isMobile = window.innerWidth <= 450;

    let html = `
        <div class="counter-segment"><span class="counter-value">${years}</span><span class="counter-label">Jahre</span></div>
        <div class="counter-segment"><span class="counter-value">${months}</span><span class="counter-label">Monate</span></div>
    `;

    if (!isMobile) {
        html += `
            <div class="counter-segment"><span class="counter-value">${weeks}</span><span class="counter-label">Wochen</span></div>
            <div class="counter-segment"><span class="counter-value">${days}</span><span class="counter-label">Tage</span></div>
            <div class="counter-segment"><span class="counter-value">${hours}</span><span class="counter-label">Stunden</span></div>
            <div class="counter-segment"><span class="counter-value">${minutes}</span><span class="counter-label">Minuten</span></div>
        `;
    } else {
        html += `<div class="counter-segment"><span class="counter-value">${totalDays}</span><span class="counter-label">Tage</span></div>`;
    }

    heroContainer.innerHTML = html;
}

function setupModal() {
    const modal = document.getElementById('entry-modal');
    const openBtn = document.getElementById('open-modal-btn');
    const closeBtn = document.getElementById('close-modal-btn');

    if (!modal || !openBtn || !closeBtn) return;

    openBtn.addEventListener('click', () => modal.classList.add('is-active'));
    closeBtn.addEventListener('click', () => modal.classList.remove('is-active'));

    modal.addEventListener('click', (e) => {
        if (e.target === modal) modal.classList.remove('is-active');
    });
}

let currentSelectedEntry = null;
let globalEntriesData = [];



function getEntryIdFromUrl() {
    const value = new URLSearchParams(window.location.search).get('id');
    const id = Number(value);
    return Number.isSafeInteger(id) && id > 0 ? id : null;
}

function clearEntryIdFromUrl() {
    const url = new URL(window.location.href);
    if (!url.searchParams.has('id')) return;
    url.searchParams.delete('id');
    history.replaceState({}, '', url);
}

function getReminderTargetName() {
    return window.currentUser === 'nathan' ? 'Luisa' : 'Nathan';
}

function updateReminderButtonLabel() {
    const button = document.getElementById('detail-remind-btn');
    const targetName = getReminderTargetName();
    if (button) {
        button.innerHTML = `Mit ${targetName} erinnern <i class="fa-solid fa-bell"></i>`;
    }
}

function closeDetailModal() {
    document.getElementById('detail-modal')?.classList.remove('is-active');
    // Falls die aktuelle History-Position vom Öffnen des Modals stammt (pushState
    // mit entryId), gehen wir einen Schritt zurück, damit Vor-/Zurück-Navigation
    // konsistent bleibt. Sonst (z.B. Deep-Link direkt geöffnet) URL einfach bereinigen.
    if (history.state && history.state.entryId) {
        history.back();
    } else {
        clearEntryIdFromUrl();
    }
}

function closeReminderModal() {
    document.getElementById('remind-modal')?.classList.remove('is-active');
}

function openReminderModal(entry) {
    if (!entry) return;
    clearEntryIdFromUrl();
    currentSelectedEntry = entry;
    document.getElementById('remind-message').value = '';
    document.getElementById('remind-modal-title').textContent = `Mit ${getReminderTargetName()} erinnern`;
    document.getElementById('detail-modal')?.classList.remove('is-active');
    document.getElementById('remind-modal').classList.add('is-active');
}

function escapeHtml(value) {
    return String(value ?? '')
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
}

function formatChatTimestamp(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat('de-DE', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
    }).format(date);
}

function getChatLabel(username) {
    if (!username) return 'Unbekannt';
    if (username === window.currentUser) return 'Du';
    if (username === 'nathan') return 'Nathan';
    if (username === 'luisa') return 'Luisa';
    return username;
}

async function loadChatReminderEntries() {
    const select = byId('chat-remind-entry');
    select.replaceChildren(new Option('Eintrag auswählen',''));
    let page = 1;
    while (true) {
        const data = await api('/api/entries?limit=100&page=' + page++);
        for (const entry of data.entries) {
            select.add(new Option(formatDateForDisplay(entry.date) + ' – ' + entry.title,entry.id));
        }
        if (!data.more) break;
    }
    select.disabled = select.length === 1;
    if (select.disabled) select.options[0].text = 'Keine Einträge vorhanden';
}

const chatRows = new Map();
let readObserver, reading = false, loadingChat = false, refreshPending = false;
const visibleIds = new Set();

async function markVisible() {
    if (reading || document.hidden || !document.hasFocus() ||
        document.querySelector('.modal-overlay.is-active') || !visibleIds.size) return;
    const ids = [...visibleIds].slice(0,50);
    reading = true;
    try {
        await api('/api/chat/read',{method:'POST',json:{ids}});
        for (const id of ids) {
            visibleIds.delete(id);
            if (chatRows.has(id)) chatRows.get(id).read_at = true;
        }
        checkUnreadChatCount().catch(report);
    } catch (error) { report(error); }
    finally { reading = false; }
}

function observeRead() {
    visibleIds.clear();
    readObserver?.disconnect();
    readObserver = new IntersectionObserver(items => {
        for (const item of items) {
            const id = Number(item.target.dataset.messageId);
            if (item.isIntersecting && item.intersectionRatio > 0) visibleIds.add(id);
            else visibleIds.delete(id);
        }
        markVisible();
    });
    for (const bubble of document.querySelectorAll('[data-message-id]')) {
        const message = chatRows.get(Number(bubble.dataset.messageId));
        if (message.sender !== window.currentUser && !message.read_at) readObserver.observe(bubble);
    }
}

function renderChatMessages(messages) {
    const container = document.getElementById('chat-messages');
    if (!container) return;

    if (!messages || messages.length === 0) {
        container.innerHTML = `
            <div class="chat-empty">
                <strong>Noch keine Nachricht</strong>
                <div>Schick den ersten Gruß oder erinnere direkt an einen gemeinsamen Moment.</div>
            </div>
        `;
        return;
    }

    container.innerHTML = messages.map(message => {
        const isReminder = message.kind === 'reminder';
        const isSelf = message.sender === window.currentUser;
        const bubbleClasses = ['chat-bubble'];
        if (isSelf) bubbleClasses.push('is-self');
        if (isReminder) bubbleClasses.push('is-reminder');

        const body = message.message || (isReminder ? 'Eine Erinnerung' : '');

        const reminderLink = isReminder && message.entry_id
            ? `<a class="chat-link" href="/gallery?id=${message.entry_id}"><i class="fa-solid fa-arrow-up-right-from-square"></i> Eintrag öffnen</a>`
            : isReminder ? '<span class="chat-link">Eintrag wurde entfernt</span>' : '';

        const deliveryStatus = isSelf && message.delivery_status
            ? `<span class="chat-status">${escapeHtml(message.delivery_status)}</span>`
            : '';

        return `
            <article data-message-id="${message.id}" class="${bubbleClasses.join(' ')}">
                <div class="chat-meta">
                    <span class="chat-sender">${escapeHtml(getChatLabel(message.sender))}${isReminder ? ' · Erinnerung' : ''}</span>
                    <span class="chat-meta-right">
                        <span>${escapeHtml(formatChatTimestamp(message.created_at))}</span>
                        ${deliveryStatus}
                    </span>
                </div>
                <div class="chat-text">${escapeHtml(body)}</div>
                ${reminderLink}
            </article>
        `;
    }).join('');


}
let lastChatSync = 0;
async function loadChatMessages(older = false) {
    const container = byId('chat-messages');
    if (!container || document.hidden) return;
    if (loadingChat) { refreshPending = true; return; }
    loadingChat = true;
    const more = byId('chat-older');
    more.disabled = true;
    try {
        const keys = [...chatRows.keys()].sort((a,b) => a-b);
        // Periodic full refresh of the latest page also picks up read receipts.
        const delta = !older && keys.length && Date.now() - lastChatSync < 15000;
        const cursor = older && keys.length ? '?before=' + keys[0] :
            delta ? '?after=' + keys.at(-1) : '';
        const data = await api('/api/chat/messages' + cursor);
        if (!older && !delta) lastChatSync = Date.now();
        if (delta && !data.messages.length) {
            markVisible();
            return;
        }
        if (delta && data.more) refreshPending = true;
        const atBottom = container.scrollHeight-container.scrollTop-container.clientHeight < 60;
        const oldHeight = container.scrollHeight, oldTop = container.scrollTop;
        if (older || !keys.length) more.hidden = !data.more;
        if (!older && !delta && keys.length && !data.more && data.messages.length &&
            !data.messages.some(message => chatRows.has(message.id))) {
            chatRows.clear();
            more.hidden = true;
        }
        if (!older && !data.messages.length) {
            chatRows.clear();
            more.hidden = true;
        }
        // A tab may have missed more than a page while suspended.
        if (!older && !delta && data.messages.length && keys.length && data.more &&
            data.messages[0].id > keys.at(-1)) {
            chatRows.clear();
            more.hidden = false;
        }
        let changed = !chatRows.size;
        for (const message of data.messages) {
            const prev = chatRows.get(message.id);
            if (!prev || prev.delivery_status !== message.delivery_status || prev.entry_id !== message.entry_id) changed = true;
            chatRows.set(message.id,message);
        }
        if (changed) {
            renderChatMessages([...chatRows.values()].sort((a,b) => a.id-b.id));
            container.scrollTop = older ? oldTop+container.scrollHeight-oldHeight :
                atBottom || !keys.length ? container.scrollHeight : oldTop;
            observeRead();
        } else markVisible();
    } catch (error) {
        report(error);
        throw error;
    } finally {
        loadingChat = false;
        more.disabled = false;
        if (refreshPending) {
            refreshPending = false;
            loadChatMessages().catch(report);
        }
    }
}

async function sendAction(button, input, url, done) {
    if (button.disabled) return;
    const message = input.value.trim();
    const signature = JSON.stringify([url,message]);
    if (button.dataset.signature !== signature) {
        button.dataset.signature = signature;
        button.dataset.actionId = crypto.randomUUID();
    }
    button.disabled = true;
    const original = input.value;
    try {
        await api(url,{method:'POST',json:{message,request_id:button.dataset.actionId}});
        if (input.value === original) input.value = '';
        delete button.dataset.signature;
        done();
    } catch (error) { report(error); }
    finally { button.disabled = false; }
}

function sendChatMessage() {
    if (!byId('chat-input').value.trim()) return;
    return sendAction(document.querySelector('#chat-form button[type=submit]'),byId('chat-input'),
        '/api/chat/send', () => loadChatMessages().catch(report));
}

async function openChatReminderModal() {
    try {
        await loadChatReminderEntries();
        byId('chat-remind-modal').classList.add('is-active');
    } catch (error) { report(error); }
}

function closeChatReminderModal() {
    byId('chat-remind-modal').classList.remove('is-active');
}

function sendChatReminder() {
    const id = byId('chat-remind-entry').value;
    if (!id) return report(new Error('Wähle zuerst einen Eintrag.'));
    return sendAction(byId('chat-send-remind-btn'),byId('chat-remind-message'),
        '/api/remind/' + id, () => {
            closeChatReminderModal();
            loadChatMessages().catch(report);
        });
}

function initChatPage() {
    const messagesContainer = document.getElementById('chat-messages');
    if (!messagesContainer) return;

    document.getElementById('chat-form')?.addEventListener('submit', (e) => {
        e.preventDefault();
        sendChatMessage();
    });

    document.getElementById('chat-input')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
            e.preventDefault();
            sendChatMessage();
        }
    });

    document.getElementById('chat-remind-shortcut')?.addEventListener('click', openChatReminderModal);
    document.getElementById('close-chat-remind-btn')?.addEventListener('click', closeChatReminderModal);
    document.getElementById('chat-send-remind-btn')?.addEventListener('click', sendChatReminder);
    document.getElementById('chat-remind-modal')?.addEventListener('click', (e) => {
        if (e.target.id === 'chat-remind-modal') {
            closeChatReminderModal();
        }
    });

    byId('chat-older').onclick = () => loadChatMessages(true).catch(report);
    window.addEventListener('focus',markVisible);
    poll(loadChatMessages,5000);
}

let galleryPage = 1;
let galleryRequest;
async function loadEntries(append = false) {
    const container = byId('entries-container');
    if (!container) return;
    const search = byId('search-input');
    const more = byId('gallery-more');
    galleryRequest?.abort();
    const controller = galleryRequest = new AbortController();
    const page = append ? galleryPage + 1 : 1;
    let url = '/api/entries?limit=3&sort=highlights';
    if (search) {
        const sort = byId('sort-select').value;
        const term = search.value.trim();
        sessionStorage.setItem('gallery_search',term);
        sessionStorage.setItem('gallery_sort',sort);
        url = '/api/entries?' + new URLSearchParams({search:term, sort, page});
        more.disabled = true;
    }
    try {
        const data = await api(url,{signal:controller.signal});
        if (controller.signal.aborted) return;
        galleryPage = page;
        if (more) more.hidden = !data.more;
        if (!append) {
            container.replaceChildren();
            globalEntriesData = [];
        }
        if (!data.entries.length && !append) {
            container.textContent = search?.value ? 'Keine passenden Erinnerungen gefunden.' : 'Hier ist es noch ganz leer. Halte euren ersten Moment fest! ✨';
        }
        for (const entry of data.entries) {
            if (globalEntriesData.some(item => item.id === entry.id)) continue;
            globalEntriesData.push(entry);
            const card = document.createElement('div');
            card.className = 'memory-card';
            card.tabIndex = 0;
            card.setAttribute('role','button');
            card.dataset.id = entry.id;
            if (entry.image_url) {
                const wrapper = document.createElement('div');
                wrapper.className = 'card-image-wrapper';
                const img = new Image();
                img.alt = '';
                img.loading = 'lazy';
                img.src = entry.image_url;
                if (/^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(entry.img_placeholder_str)) {
                    wrapper.style.backgroundImage = 'url(' + entry.img_placeholder_str + ')';
                    wrapper.style.backgroundSize = 'cover';
                }
                img.onerror = () => { img.alt = 'Foto konnte nicht geladen werden'; };
                wrapper.append(img);
                if (entry.motion_url) {
                    const badge = document.createElement('span');
                    badge.className = 'live-badge';
                    badge.textContent = '◉ LIVE';
                    wrapper.append(badge);
                }
                card.append(wrapper);
            }
            card.insertAdjacentHTML('beforeend', `<div class="card-content"><div class="card-header-flex">
                <h4 class="card-title">${escapeHtml(entry.title)}</h4><div class="card-date-row">
                <span class="card-date">${escapeHtml(formatDateForDisplay(entry.date))}</span>
                <span class="card-time-ago">${escapeHtml(entry.time_ago)}</span></div></div></div>`);
            container.append(card);
            setupInteractionFeatures(card,entry);
        }
    } catch (error) {
        if (!controller.signal.aborted) {
            container.querySelectorAll('.skeleton-card').forEach(el => el.remove());
            if (!container.children.length) {
                const retry = document.createElement('button');
                retry.className = 'btn-submit';
                retry.textContent = 'Erinnerungen erneut laden';
                retry.onclick = () => loadEntries();
                container.replaceChildren(retry);
            }
            report(error);
        }
    } finally {
        if (more && !controller.signal.aborted) more.disabled = false;
    }
}

async function restoreDetail() {
    const id = getEntryIdFromUrl();
    if (!id) return byId('detail-modal').classList.remove('is-active');
    try {
        const {entry} = await api('/api/entries/' + id);
        if (getEntryIdFromUrl() === id) openDetailModal(entry);
    } catch (error) {
        if (getEntryIdFromUrl() === id) {
            clearEntryIdFromUrl();
            report(error);
        }
    }
}

function initGallery() {
    if (!byId('entries-container')) return;
    const search = byId('search-input');
    if (search) {
        const sort = byId('sort-select');
        search.value = sessionStorage.getItem('gallery_search') || '';
        sort.value = sessionStorage.getItem('gallery_sort') || 'newest';
        let timer;
        search.oninput = () => {
            galleryRequest?.abort();
            clearTimeout(timer);
            timer = setTimeout(loadEntries,350);
        };
        sort.onchange = () => { clearTimeout(timer); loadEntries(); };
        byId('gallery-more').onclick = () => loadEntries(true);
    }
    document.addEventListener('click', () => byId('context-menu').style.display = 'none');
    loadEntries();
    restoreDetail();
    window.addEventListener('popstate',restoreDetail);
}

function stopMotion() {
    const video = byId('detail-image-container')?.querySelector('video');
    if (!video) return;
    video.onerror = null;
    video.pause();
    video.removeAttribute('src');
    video.load();
    video.remove();
}

function addMotion(container, img, entry) {
    const play = document.createElement('button');
    play.type = 'button';
    play.className = 'live-play';
    play.textContent = '▶ Live Photo';
    play.setAttribute('aria-label', 'Live Photo abspielen');
    container.append(play);
    play.onclick = () => {
        const video = document.createElement('video');
        video.playsInline = true;
        video.controls = true;
        video.poster = entry.image_url;
        video.setAttribute('aria-label', entry.title);
        video.src = entry.motion_url;
        play.hidden = img.hidden = true;
        container.append(video);
        const restore = failed => {
            if (!video.isConnected) return;
            stopMotion();
            play.hidden = img.hidden = false;
            play.focus({preventScroll: true});
            if (failed) report(new Error('Der Clip konnte nicht abgespielt werden. Tippe zum Wiederholen auf Live Photo.'));
        };
        video.onended = () => restore(false);
        video.onerror = () => restore(true);
        video.focus({preventScroll:true});
        video.play().catch(() => restore(true));
    };
}

function openDetailModal(entry) {
    currentSelectedEntry = entry;
    document.getElementById('detail-title').textContent = entry.title;
    document.getElementById('detail-date').textContent = formatDateForDisplay(entry.date);
    document.getElementById('detail-text').textContent = entry.text;
    updateReminderButtonLabel();
    
    // --- Ersteller (created_by) befüllen & anzeigen ---
    const createdByEl = document.getElementById('detail-createdby');
    const createdByTextEl = document.getElementById('detail-createdby-text');
    
    if (createdByEl) {
        if (entry.created_by) {
            if (createdByTextEl) {
                createdByTextEl.textContent = `Erstellt von ${entry.created_by}`;
            } else {
                createdByEl.textContent = `Erstellt von ${entry.created_by}`;
            }
            createdByEl.style.display = 'inline-flex';
        } else {
            // Ausblenden, falls bei älteren Einträgen kein Ersteller vorhanden ist
            createdByEl.style.display = 'none';
        }
    }

    const imgContainer = document.getElementById('detail-image-container');
    
    stopMotion();
    imgContainer.replaceChildren();
    if (entry.image_url) {
        const img = new Image();
        img.src = entry.image_url;
        img.alt = entry.title;
        imgContainer.append(img);
        if (entry.motion_url) addMotion(imgContainer, img, entry);
    }
    document.getElementById('detail-modal').classList.add('is-active');
}

function setupInteractionFeatures(card,entry) {
        const contextMenu = byId('context-menu');
        card.addEventListener('keydown', e => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                openEntryFromCard(entry);
            }
        });
        let pressTimer;
        let isLongPress = false;

        const startPress = (e) => {
            isLongPress = false;
            pressTimer = setTimeout(() => {
                isLongPress = true;
                currentSelectedEntry = entry;
                
                const pageX = e.pageX || (e.touches ? e.touches[0].pageX : 0);
                const pageY = e.pageY || (e.touches ? e.touches[0].pageY : 0);
                
                contextMenu.style.display = 'block';
                contextMenu.style.top = Math.min(pageY,scrollY+innerHeight-contextMenu.offsetHeight-8)+'px';
                contextMenu.style.left = Math.min(pageX,scrollX+innerWidth-contextMenu.offsetWidth-8)+'px';
            }, 700);
        };

        const cancelPress = () => { clearTimeout(pressTimer); };

        card.addEventListener('mousedown', startPress);
        card.addEventListener('mouseup', cancelPress);
        card.addEventListener('mouseleave', cancelPress);
        
        card.addEventListener('touchstart', startPress);
        card.addEventListener('touchend', cancelPress);
        card.addEventListener('touchmove', cancelPress);

        card.addEventListener('click', (e) => {
            if (isLongPress || contextMenu.style.display === 'block') {
                if (isLongPress) e.stopPropagation();
                e.preventDefault();
                return;
            }
            openEntryFromCard(entry);
        });
}

// Öffnet den Eintrag als Modal statt die Seite neu zu laden. Die URL wird trotzdem
// per pushState aktualisiert (Deep-Linking, Teilen, Push-Erinnerungen bleiben so
// funktionsfähig), aber Galerie-Zustand (Suche/Sortierung) geht dabei nie verloren.
function openEntryFromCard(entry) {
    if (!entry) return;
    const url = new URL(window.location.href);
    url.searchParams.set('id', entry.id);
    history.pushState({ entryId: entry.id }, '', url);
    openDetailModal(entry);
}

function openEditModal(entry) {
    clearEntryIdFromUrl();
    byId("edit-version").value = entry.version;
    const input = byId("edit-media");
    input.value = "";
    input.dataset.live = String(!!entry.motion_url);
    input.form.elements.remove_motion.checked = false;
    describeMedia(input);
    const editForm = document.getElementById('edit-form');
    editForm.action = `/edit_entry/${entry.id}`;
    
    document.getElementById('edit-title').value = entry.title;
    document.getElementById('edit-text').value = entry.text;
    document.getElementById('edit-date').value = entry.date;
    
    document.getElementById('detail-modal').classList.remove('is-active');
    document.getElementById('edit-modal').classList.add('is-active');
}

async function deleteEntryHandler(entryId) {
    if (!confirm('Möchtest du diese Erinnerung wirklich löschen?')) return;
    try {
        await api('/delete_entry/'+entryId,{method:'DELETE',headers:{'If-Match':'"'+currentSelectedEntry.version+'"'}});
        clearEntryIdFromUrl();
        location.reload();
    } catch (error) { report(error); }
}

function setupManagementModals() {
    document.getElementById('close-detail-btn')?.addEventListener('click', closeDetailModal);
    document.getElementById('close-edit-btn')?.addEventListener('click', () => document.getElementById('edit-modal').classList.remove('is-active'));
    document.getElementById('close-remind-modal-btn')?.addEventListener('click', closeReminderModal);

    document.getElementById('detail-edit-btn')?.addEventListener('click', () => openEditModal(currentSelectedEntry));
    document.getElementById('detail-delete-btn')?.addEventListener('click', () => deleteEntryHandler(currentSelectedEntry.id));
    document.getElementById('detail-remind-btn')?.addEventListener('click', () => openReminderModal(currentSelectedEntry));

    document.getElementById('context-edit')?.addEventListener('click', () => openEditModal(currentSelectedEntry));
    document.getElementById('context-delete')?.addEventListener('click', () => deleteEntryHandler(currentSelectedEntry.id));
}

function setupTheme() {
    const toggleBtn = document.getElementById('theme-toggle-btn');
    if (!toggleBtn) return;

    const currentTheme = localStorage.getItem('theme') || 'light';
    document.documentElement.setAttribute('data-theme', currentTheme);
    updateThemeIcon(currentTheme);

    toggleBtn.addEventListener('click', () => {
        const theme = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', theme);
        localStorage.setItem('theme', theme);
        updateThemeIcon(theme);
    });
}

function updateThemeIcon(theme) {
    const icon = document.querySelector('#theme-toggle-btn i');
    if (!icon) return;
    if (theme === 'dark') {
        icon.className = 'fa-solid fa-sun';
    } else {
        icon.className = 'fa-solid fa-moon';
    }
}

function setHeroTitle() {
    const titles = [
        "Zusammen seit...",
        "Wie lange wir schon Hand in Hand gehen...",
        "Unsere gemeinsame Reise begann vor...",
        "Das Glück begann vor..."
    ];
    const randomIndex = Math.floor(Math.random() * titles.length);
    const heroTitle = document.getElementById('hero-title');
    if (heroTitle) {
        heroTitle.textContent = titles[randomIndex];
    }
}

function urlBase64ToUint8Array(base64String) {
    const padding = '='.repeat((4 - base64String.length % 4) % 4);
    const base64 = (base64String + padding).replace(/\-/g, '+').replace(/_/g, '/');
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; ++i) {
        outputArray[i] = rawData.charCodeAt(i);
    }
    return outputArray;
}

const VAPID_PUBLIC_KEY = window.vapidPublicKey || "";
const PUSH_VAPID_KEY_STORAGE = 'push_vapid_public_key';

let pushServiceWorkerRegistration = null;
let currentPushStatus = 'inactive';

function canUsePushNotifications() {
    return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
}

function openPushModal(message) {
    const modal = document.getElementById('push-modal');
    const text = document.getElementById('push-modal-text');
    if (text && message) {
        text.textContent = message;
    }
    if (modal) {
        modal.classList.add('is-active');
    }
}

function closePushModal() {
    document.getElementById('push-modal')?.classList.remove('is-active');
    localStorage.setItem('push_modal_dismissed', 'true');
}

function closePushInfoModal() {
    document.getElementById('push-info-modal')?.classList.remove('is-active');
}

async function registerPushServiceWorker() {
    if (!pushServiceWorkerRegistration) {
        await navigator.serviceWorker.register('/sw.js');
        pushServiceWorkerRegistration = await navigator.serviceWorker.ready;
    }
    return pushServiceWorkerRegistration;
}

async function syncPushSubscription(subscription) {
    await api('/api/subscribe',{method:'POST',json:{subscription}});
    localStorage.setItem(PUSH_VAPID_KEY_STORAGE,VAPID_PUBLIC_KEY);
}

function updatePushStatusUI(status) {
    currentPushStatus = status;
    const btn = document.getElementById('push-status-btn');
    const dot = btn ? btn.querySelector('.push-dot') : null;
    const icon = btn ? btn.querySelector('i') : null;

    if (!btn) return;

    if (status === 'active') {
        if (icon) {
            icon.className = 'fa-solid fa-bell';
            icon.style.color = 'var(--accent)';
        }
        if (dot) dot.style.display = 'none';
        btn.title = 'Push-Benachrichtigungen aktiv';
    } else if (status === 'denied') {
        if (icon) {
            icon.className = 'fa-solid fa-bell-slash';
            icon.style.color = 'var(--text-muted)';
        }
        if (dot) dot.style.display = 'none';
        btn.title = 'Push-Benachrichtigungen blockiert';
    } else if (status === 'ios-not-pwa') {
        if (icon) {
            icon.className = 'fa-regular fa-bell';
            icon.style.color = 'var(--text-muted)';
        }
        if (dot) {
            dot.style.display = 'block';
            dot.style.backgroundColor = '#e53e3e';
        }
        btn.title = 'Push aktivieren (iOS Home-Bildschirm benötigt)';
    } else if (status === 'unsupported' || status === 'unconfigured') {
        if (icon) {
            icon.className = 'fa-solid fa-bell-slash';
            icon.style.color = 'var(--text-muted)';
        }
        if (dot) dot.style.display = 'none';
        btn.title = 'Push nicht unterstützt';
    } else {
        // Inactive / default state
        if (icon) {
            icon.className = 'fa-regular fa-bell';
            icon.style.color = 'var(--text-main)';
        }
        if (dot) {
            dot.style.display = 'block';
            dot.style.backgroundColor = 'var(--accent)';
        }
        btn.title = 'Push-Benachrichtigungen einrichten';
    }
}

function handlePushStatusClick() {
    if (currentPushStatus === 'active') {
        document.getElementById('push-info-modal')?.classList.add('is-active');
    } else if (currentPushStatus === 'denied') {
        openPushModal('Du hast Benachrichtigungen für diese Seite blockiert. Bitte setze die Berechtigungen in deinen Browser-Einstellungen zurück (Klick auf das Schloss-Symbol neben der URL) und klicke hier erneut, um sie zu aktivieren. 💕');
    } else if (currentPushStatus === 'ios-not-pwa') {
        openPushModal('Auf dem iPhone/iPad unterstützt Safari Push-Benachrichtigungen nur, wenn die Seite als App auf dem Home-Bildschirm installiert ist.\n\nFüge uns hinzu: Tippe auf Teilen (Viereck mit Pfeil) -> Zum Home-Bildschirm und öffne das Memorybook von dort. 💕');
    } else if (currentPushStatus === 'unsupported' || currentPushStatus === 'unconfigured') {
        openPushModal('Dein aktueller Browser unterstützt leider keine Push-Benachrichtigungen oder die Serverkonfiguration fehlt. Bitte verwende Safari (iOS), Chrome oder Firefox. 🥺');
    } else {
        openPushModal('Damit du Benachrichtigungen für neue Erinnerungen und Nachrichten erhältst, aktiviere sie bitte per Klick.');
    }
}

async function sendTestPushNotification() {
    const btn = document.getElementById('send-test-push-btn');
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = 'Sendet... <i class="fa-solid fa-spinner fa-spin"></i>';
    }
    try {
        await api('/api/push/test',{method:'POST'});
        alert('Test-Benachrichtigung für dieses Gerät vorgemerkt.');
    } catch (err) {
        console.error('Test push error:', err);
        alert('Test-Benachrichtigung fehlgeschlagen. Bitte stelle sicher, dass dein Gerät Internetverbindung hat.');
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = 'Test-Benachrichtigung senden <i class="fa-solid fa-paper-plane"></i>';
        }
        document.getElementById('push-info-modal')?.classList.remove('is-active');
    }
}

async function forceReRegisterPush() {
    const consent = confirm('Möchtest du das aktuelle Push-Abonnement zurücksetzen und neu registrieren?');
    if (!consent) return;

    document.getElementById('push-info-modal')?.classList.remove('is-active');
    updatePushStatusUI('inactive');

    try {
        if ('serviceWorker' in navigator) {
            await api('/api/unsubscribe',{method:'POST'});
            const register = await navigator.serviceWorker.ready;
            const subscription = await register.pushManager.getSubscription();
            if (subscription) {
                await subscription.unsubscribe();
                console.log('Altes Push-Abo gelöscht.');
            }
        }
        localStorage.removeItem(PUSH_VAPID_KEY_STORAGE);
        await enablePushNotifications();
    } catch (error) {
        console.error('Resetting subscription failed:', error);
        openPushModal('Zurücksetzen fehlgeschlagen. Versuche es über den normalen Aktivieren-Button.');
    }
}

async function enablePushNotifications() {
    if (!canUsePushNotifications()) {
        openPushModal('Dein Browser unterstützt Push-Benachrichtigungen nicht.');
        return;
    }

    if (!VAPID_PUBLIC_KEY) {
        openPushModal('Push-Benachrichtigungen sind serverseitig nicht konfiguriert.');
        return;
    }

    const isIOS = isAppleMobile();
    const isStandalone = window.navigator.standalone === true || window.matchMedia('(display-mode: standalone)').matches;
    if (isIOS && !isStandalone) {
        openPushModal('Um Benachrichtigungen auf dem iPhone zu aktivieren, füge diese Seite zuerst über den Teilen-Button zum Home-Bildschirm hinzu und öffne sie von dort als App. 💕');
        return;
    }

    try {
        const permission = Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
        if (permission !== 'granted') {
            openPushModal('Ohne erlaubte Benachrichtigungen können wir keine Push-Nachrichten senden. Bitte erlaube Benachrichtigungen in deinen Website-Einstellungen.');
            updatePushStatusUI(permission === 'denied' ? 'denied' : 'inactive');
            return;
        }

        const register = await registerPushServiceWorker();
        const subscription = await register.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(VAPID_PUBLIC_KEY)
        });

        await syncPushSubscription(subscription);
        localStorage.removeItem('push_opt_out');
        closePushModal();
        updatePushStatusUI('active');
        alert('Super! Benachrichtigungen wurden erfolgreich aktiviert. 💕');
    } catch (error) {
        console.error('Fehler bei der Push-Registrierung:', error);
        openPushModal('Die Aktivierung ist fehlgeschlagen. Bitte versuche es noch einmal.');
        updatePushStatusUI('inactive');
    }
}

function isAppleMobile() {
    return /iPad|iPhone|iPod/.test(navigator.userAgent) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

async function initPushNotifications() {
    if (isAppleMobile() && !navigator.standalone &&
        !matchMedia('(display-mode: standalone)').matches) {
        updatePushStatusUI('ios-not-pwa');
        return;
    }
    if (localStorage.getItem('push_opt_out')) return updatePushStatusUI('inactive');
    if (!canUsePushNotifications()) {
        updatePushStatusUI('unsupported');
        return;
    }

    if (!VAPID_PUBLIC_KEY) {
        updatePushStatusUI('unconfigured');
        return;
    }

    try {
        const register = await registerPushServiceWorker();
        let subscription = await register.pushManager.getSubscription();

        if (subscription) {
            try {
                const storedKey = localStorage.getItem(PUSH_VAPID_KEY_STORAGE);
                if (storedKey && storedKey !== VAPID_PUBLIC_KEY) {
                    console.log('VAPID-Key geändert. Setze Abo zurück...');
                    await subscription.unsubscribe();
                    subscription = null;
                }
            } catch (error) {
                console.warn('Fehler beim Prüfen des gespeicherten Keys:', error);
            }
        }

        if (subscription && Notification.permission === 'granted') {
            await syncPushSubscription(subscription);
            updatePushStatusUI('active');
            return;
        }

        if (Notification.permission === 'granted') {
            try {
                const newSub = await register.pushManager.subscribe({
                    userVisibleOnly: true,
                    applicationServerKey: urlBase64ToUint8Array(VAPID_PUBLIC_KEY)
                });
                await syncPushSubscription(newSub);
                updatePushStatusUI('active');
            } catch (subErr) {
                console.error('Fehler beim automatischen Abonnieren trotz Berechtigung:', subErr);
                updatePushStatusUI('inactive');
            }
        } else if (Notification.permission === 'denied') {
            updatePushStatusUI('denied');
        } else {
            updatePushStatusUI('inactive');
            const promptDismissed = localStorage.getItem('push_modal_dismissed');
            if (!promptDismissed && !getEntryIdFromUrl() && !document.querySelector('.modal-overlay.is-active')) {
                openPushModal('Damit du Benachrichtigungen für neue Erinnerungen und Nachrichten erhältst, aktiviere sie bitte per Klick.');
            }
        }
    } catch (error) {
        console.error('Fehler beim Vorbereiten der Push-Benachrichtigungen:', error);
        updatePushStatusUI('inactive');
    }
}

function sendReminderPush() {
    if (!currentSelectedEntry) return;
    return sendAction(byId('send-remind-btn'),byId('remind-message'),
        '/api/remind/'+currentSelectedEntry.id,closeReminderModal);
}

async function disablePush() {
    try {
        await api('/api/unsubscribe',{method:'POST'});
        localStorage.setItem('push_opt_out','true');
        const registration = await navigator.serviceWorker.getRegistration();
        const sub = await registration?.pushManager.getSubscription();
        await sub?.unsubscribe();
        updatePushStatusUI('inactive');
        closePushInfoModal();
    } catch (error) { report(error); }
}

// PWA Install Prompt with beforeinstallprompt
let deferredPrompt = null;
let pwaInstallDismissed = false;

function showPWAInstallBanner() {
    const banner = document.getElementById('pwa-install-banner');
    if (banner && !pwaInstallDismissed) {
        banner.style.display = 'block';
    }
}

function hidePWAInstallBanner() {
    const banner = document.getElementById('pwa-install-banner');
    if (banner) {
        banner.style.display = 'none';
    }
}

function dismissPWAInstallBanner() {
    pwaInstallDismissed = true;
    localStorage.setItem('pwa_install_dismissed', Date.now().toString());
    hidePWAInstallBanner();
}

// Listen for beforeinstallprompt event
window.addEventListener('beforeinstallprompt', (e) => {
    console.log('beforeinstallprompt event fired');
    // Prevent Chrome 67 and earlier from automatically showing the prompt
    e.preventDefault();
    
    // Stash the event so it can be triggered later
    deferredPrompt = e;
    
    // Check if user has dismissed it recently
    const dismissed = localStorage.getItem('pwa_install_dismissed');
    if (dismissed) {
        const dismissedTime = parseInt(dismissed, 10);
        const oneWeek = 7 * 24 * 60 * 60 * 1000;
        if (Date.now() - dismissedTime < oneWeek) {
            console.log('PWA install dismissed recently, not showing banner');
            return; // Don't show if dismissed less than a week ago
        }
    }
    
    // Show the install banner after a short delay
    setTimeout(() => {
        console.log('Showing PWA install banner');
        showPWAInstallBanner();
    }, 2000);
});

// Listen for app installed event
window.addEventListener('appinstalled', () => {
    // Clear the deferredPrompt
    deferredPrompt = null;
    // Hide the banner
    hidePWAInstallBanner();
});

// Handle install button click
document.getElementById('pwa-install-btn')?.addEventListener('click', async (e) => {
    if (!deferredPrompt) {
        return;
    }
    
    // Show the install prompt
    deferredPrompt.prompt();
    
    // Wait for the user to respond to the prompt
    const { outcome } = await deferredPrompt.userChoice;
    
    // Clear the deferredPrompt
    deferredPrompt = null;
    
    // Hide the banner regardless of outcome
    hidePWAInstallBanner();
    
    // Log the outcome
    console.log(`User response to install prompt: ${outcome}`);
});

// Handle dismiss button click
document.getElementById('pwa-install-dismiss-btn')?.addEventListener('click', dismissPWAInstallBanner);

function initPWAInstallPrompt() {
    // Check if already installed as PWA
    const isStandalone = window.navigator.standalone === true || window.matchMedia('(display-mode: standalone)').matches;
    if (isStandalone) {
        return;
    }
    
    // The beforeinstallprompt event will handle showing the banner
    // No need for manual detection anymore
}

async function checkUnreadChatCount() {
    const {unread_count: count} = await api('/api/chat/unread_count');
    for (const badge of document.querySelectorAll('.chat-badge')) {
        badge.textContent = count > 99 ? '99+' : count;
        badge.style.display = count ? 'flex' : 'none';
    }
}

// One request per task at a time. Slow down after failures and suspend hidden tabs.
function poll(task, interval) {
    let timer, busy = false, delay = interval;
    async function run() {
        clearTimeout(timer);
        if (document.hidden || busy) return;
        busy = true;
        try {
            await task();
            delay = interval;
        } catch (error) {
            delay = Math.min(delay*2,60000);
            if (task !== loadChatMessages) report(error);
        } finally {
            busy = false;
            if (!document.hidden) timer = setTimeout(run,delay);
        }
    }
    document.addEventListener('visibilitychange',run);
    window.addEventListener('online',run);
    run();
}

async function pingPresence() {
    const dot = byId('chat-partner-status');
    try {
        const {partner_online: online} = await api('/api/presence/ping',{method:'POST'});
        if (dot) {
            dot.classList.toggle('is-online',online === true);
            dot.title = online === null ? 'Status unbekannt' : online ? 'Gerade online' : 'Gerade nicht online';
        }
    } catch (error) {
        if (dot) {
            dot.title = 'Status unbekannt';
            dot.classList.remove('is-online');
        }
        throw error;
    }
}

function initBottomNavActiveState() {
    const currentPath = window.location.pathname;
    const items = document.querySelectorAll('.bottom-nav-item');
    items.forEach(item => {
        const href = item.getAttribute('href');
        if (currentPath === href) {
            item.classList.add('is-active');
        } else {
            item.classList.remove('is-active');
        }
    });
}

document.addEventListener('DOMContentLoaded', () => {
    // Set default creation form date to today
    const dateInput = document.getElementById("date");
    if (dateInput) {
        dateInput.value = new Intl.DateTimeFormat('sv-SE',{timeZone:window.appZone}).format(new Date());
    }

    setHeroTitle();
    updateCounter();
    setInterval(updateCounter, 60000); 
    
    setupForms();
    setupDialogs();
    setupModal();
    setupManagementModals(); 
    initGallery();
    setupTheme();
    initPushNotifications();
    initChatPage();
    poll(checkUnreadChatCount,12000);
    poll(pingPresence,20000);
    byId('stop-push-btn').onclick = disablePush;
    initBottomNavActiveState();
    initPWAInstallPrompt();

    document.getElementById('enable-push-btn')?.addEventListener('click', enablePushNotifications);
    document.getElementById('close-push-modal-btn')?.addEventListener('click', closePushModal);
    document.getElementById('send-remind-btn')?.addEventListener('click', sendReminderPush);
    
    // Status button and testing actions
    document.getElementById('push-status-btn')?.addEventListener('click', handlePushStatusClick);
    document.getElementById('send-test-push-btn')?.addEventListener('click', sendTestPushNotification);
    document.getElementById('disable-push-local-btn')?.addEventListener('click', forceReRegisterPush);
    document.getElementById('close-push-info-modal-btn')?.addEventListener('click', closePushInfoModal);

    document.getElementById('push-modal')?.addEventListener('click', (e) => {
        if (e.target.id === 'push-modal') {
            closePushModal();
        }
    });
    document.getElementById('push-info-modal')?.addEventListener('click', (e) => {
        if (e.target.id === 'push-info-modal') {
            closePushInfoModal();
        }
    });
    document.getElementById('remind-modal')?.addEventListener('click', (e) => {
        if (e.target.id === 'remind-modal') {
            closeReminderModal();
        }
    });
});

navigator.serviceWorker?.addEventListener('message', event => {
    if (event.data?.type !== 'REFRESH') return;
    if (document.querySelector('.modal-overlay.is-active:not(#detail-modal)')) return;
    if (byId('chat-messages')) loadChatMessages().catch(report);
    if (byId('entries-container')) {
        loadEntries();
        if (getEntryIdFromUrl()) restoreDetail();
    }
});
