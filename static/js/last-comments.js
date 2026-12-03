/**
 * PyRemark42 - Last Comments Widget (host-page script)
 *
 * Mirrors Remark42's last-comments.js: populates every element with class
 * `remark42__last-comments` using GET /api/v1/last/{max}?site={site_id}.
 */
(function () {
    'use strict';

    var CLASS_NAME = 'remark42__last-comments';
    var DEFAULT_MAX = 15;

    function esc(s) {
        var d = document.createElement('div');
        d.textContent = s == null ? '' : String(s);
        return d.innerHTML;
    }

    function init() {
        var nodes = Array.prototype.slice.call(document.getElementsByClassName(CLASS_NAME));
        var cfg = window.remark_config;
        if (!nodes.length || !cfg || !cfg.site_id) return;

        var host = (cfg.host || window.location.origin).replace(/\/$/, '');
        nodes.forEach(function (node) {
            var max = parseInt(node.dataset.max, 10) || cfg.max_last_comments || DEFAULT_MAX;
            var url = host + '/api/v1/last/' + max + '?site=' + encodeURIComponent(cfg.site_id);
            fetch(url)
                .then(function (r) {
                    if (!r.ok) throw new Error('HTTP ' + r.status);
                    return r.json();
                })
                .then(function (comments) {
                    if (!comments.length) {
                        node.innerHTML = '<div class="remark42-last-comments__empty">No comments yet.</div>';
                        return;
                    }
                    node.innerHTML = comments
                        .map(function (c) {
                            var link = (c.locator && c.locator.url ? c.locator.url : '') + '#remark42__comment-' + c.id;
                            return (
                                '<div class="remark42-last-comments__item" style="padding:10px 0;border-bottom:1px solid #e5e7eb;">' +
                                    '<div style="font-size:13px;margin-bottom:4px;">' +
                                        '<strong>' + esc(c.user && c.user.name) + '</strong> ' +
                                        '<span style="color:#6b7280;font-size:12px;">' + esc(new Date(c.time).toLocaleString()) + '</span>' +
                                    '</div>' +
                                    '<div style="font-size:14px;margin-bottom:4px;">' + (c.text || '') + '</div>' +
                                    '<a href="' + esc(link) + '" style="font-size:12px;">' + esc(c.title || link) + '</a>' +
                                '</div>'
                            );
                        })
                        .join('');
                })
                .catch(function (err) {
                    console.error('PyRemark42 last-comments error:', err);
                });
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
