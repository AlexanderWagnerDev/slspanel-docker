function generateKey(prefix, bytes) {
    const arr = new Uint8Array(bytes);
    window.crypto.getRandomValues(arr);
    return prefix + Array.from(arr).map(b => b.toString(16).padStart(2, '0')).join('');
}
document.addEventListener('DOMContentLoaded', function(){
    const publisherInput = document.getElementById('publisher');
    const playerInput = document.getElementById('player');
    if (publisherInput && !publisherInput.value) {
        publisherInput.value = generateKey('live_', 16);
    }
    if (playerInput && !playerInput.value) {
        playerInput.value = generateKey('play_', 16);
    }
    initializeStats();
});
async function copyToClipboard(element) {
    const text = element.dataset.url;
    if (navigator.clipboard?.writeText) {
        try {
            await navigator.clipboard.writeText(text);
            showCopyFeedback(element);
            return;
        } catch (err) {
            // Fall through to the legacy path when permission is denied.
        }
    }
    copyToClipboardFallback(text, element);
}
function copyToClipboardFallback(text, element) {
    // navigator.clipboard is unavailable on plain-HTTP origins. Show the value
    // in a temporary read-only field so the user can copy it with Ctrl+C.
    // This avoids deprecated clipboard APIs.
    try {
        const textArea = document.createElement('textarea');
        textArea.value = text;
        textArea.setAttribute('readonly', '');
        textArea.className = 'manual-copy-field';
        const feedback = element.nextElementSibling;
        const anchor = feedback?.classList.contains('copy-feedback') ? feedback : element;
        const existing = anchor.nextElementSibling;
        if (existing?.classList?.contains('manual-copy-field')) existing.remove();
        anchor.after(textArea);
        textArea.focus();
        textArea.select();
        showCopyManual(element);
        setTimeout(() => textArea.remove(), 5000);
    } catch (err) {
        showCopyError(element);
    }
}
function showCopyFeedback(element) {
    const feedback = element.nextElementSibling;
    if(feedback) {
        feedback.textContent = window.translations.copiedText;
        feedback.classList.add('visible');
        setTimeout(() => {
            feedback.textContent = '';
            feedback.classList.remove('visible');
        }, 2000);
    }
}
function showCopyManual(element) {
    const feedback = element.nextElementSibling;
    if(feedback?.classList.contains('copy-feedback')) {
        feedback.textContent = window.translations.copyManual;
        feedback.classList.add('visible');
        setTimeout(() => {
            feedback.textContent = '';
            feedback.classList.remove('visible');
        }, 2000);
    }
}
function showCopyError(element) {
    const feedback = element.nextElementSibling;
    if(feedback) {
        feedback.textContent = window.translations.copyError;
        feedback.classList.add('visible', 'text-danger');
        setTimeout(() => {
            feedback.textContent = '';
            feedback.classList.remove('visible', 'text-danger');
        }, 2000);
    }
}
function initializeStats() {
    const statsContainers = document.querySelectorAll('[id^="stats-"]');
    if (statsContainers.length === 0) {
        return;
    }
    const refresh = () => {
        statsContainers.forEach(container => {
            const publisherKey = container.dataset.publisherKey;
            if (publisherKey) {
                loadStats(publisherKey);
            }
        });
    };
    refresh();
    setInterval(refresh, 1000);
}
function escapeHtml(value) {
    return String(value)
        .replaceAll('&', '&amp;')
        .replaceAll('<', '&lt;')
        .replaceAll('>', '&gt;')
        .replaceAll('"', '&quot;')
        .replaceAll("'", '&#39;');
}
function orDash(value, suffix) {
    // stats.v1 reports unknown values as null, never as 0.
    if (value === null || value === undefined) return '&ndash;';
    return `${escapeHtml(value)}${suffix || ''}`;
}
// Renders sls-srtla `stats.v1` (GET /api/v1/stats/{publisher}, proxied by the panel).
function renderStats(data) {
    const translations = window.translations || {};
    const rtt = typeof data.rtt_ms === 'number' ? data.rtt_ms.toFixed(2) : null;
    const dropped = data.pkt_dropped_total || 0;
    const state = typeof data.state === 'string' ? data.state : 'unknown';
    const statusClass = state === 'live' ? 'text-success' : 'text-warning';
    const links = Array.isArray(data.links) ? data.links : null;
    const linksHtml = links ? `
                        <div class="col-md-4 col-6">
                            <p>${translations.srtlaLinks}:</p>
                            <strong>${links.filter(l => l && l.state !== 'gone' && !l.stale).length} / ${links.length}</strong>
                        </div>` : '';
    return `
                <div class="mt-2 p-2 bg-dark bg-opacity-50 rounded">
                    <h6 class="mb-2">${translations.streamStatistics}</h6>
                    <div class="row g-2">
                        <div class="col-md-4 col-6">
                            <p>${translations.bitrate}:</p>
                            <strong>${orDash(data.bitrate_kbps, ' kbps')}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.latency}:</p>
                            <strong>${orDash(data.latency_ms, ' ms')}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.rtt}:</p>
                            <strong>${orDash(rtt, ' ms')}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.buffer}:</p>
                            <strong>${orDash(data.buffer_ms, ' ms')}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.droppedPackets}:</p>
                            <strong class="${dropped > 0 ? 'text-warning' : ''}">${escapeHtml(dropped)}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.uptime}:</p>
                            <strong>${formatUptime(data.uptime_s || 0)}</strong>
                        </div>
                        <div class="col-md-4 col-6">
                            <p>${translations.connectedPlayers}:</p>
                            <strong>${orDash(data.players)}</strong>
                        </div>${linksHtml}
                        <div class="col-12 mt-2">
                            <p>${translations.status}:</p>
                            <span class="${statusClass} fw-bold"> ${escapeHtml(state.toUpperCase())}</span>
                        </div>
                    </div>
                </div>
            `;
}
function loadStats(publisherKey) {
    const statsContainer = document.getElementById(`stats-${publisherKey}`);
    if (!statsContainer) {
        return;
    }
    const langCode = document.documentElement.lang || 'en';
    const url = `/${langCode}/sls-stats/${encodeURIComponent(publisherKey)}/`;
    fetch(url)
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            const translations = window.translations || {};
            if (data.error) {
                statsContainer.innerHTML = `<p class="text-danger">${escapeHtml(data.error)}</p>`;
                return;
            }
            if (!data.publisher_connected) {
                statsContainer.innerHTML = `<p class="text-muted"><em>${translations.statsNotAvailable}</em></p>`;
                return;
            }
            statsContainer.innerHTML = renderStats(data);
        })
        .catch(() => {
            statsContainer.innerHTML = `<p><em>${window.translations.statsNotAvailable}</em></p>`;
        });
}
function formatUptime(seconds) {
    if (!seconds) return '00:00:00';
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const secs = seconds % 60;
    const time = `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    return days > 0 ? `${days}d ${time}` : time;
}

if (typeof module !== 'undefined' && module.exports) {
    module.exports = { copyToClipboard, copyToClipboardFallback, loadStats, renderStats, formatUptime };
}