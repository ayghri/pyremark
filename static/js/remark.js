/**
 * PyRemark42 - Built-in Fallback Comment Widget (runs inside /web/iframe.html)
 *
 * Full Remark42 REST API (/api/v1/*) & Auth API (/auth/*) parity fallback widget:
 *   - Markdown toolbar + live Preview tab + image upload (POST /api/v1/picture)
 *   - Multi-level nested comment tree, sorting, pinned comments banner, score thresholds
 *   - Admin controls (Pin/Unpin, Delete, Verify, Block, Toggle Read-Only)
 *   - User comments drawer (GET /api/v1/comments), RSS links, GDPR export
 */
(function () {
    'use strict';

    var STYLES = `
        .pr-widget {
            --pr-bg: #ffffff;
            --pr-bg-secondary: #f8f9fa;
            --pr-bg-tertiary: #e9ecef;
            --pr-text: #212529;
            --pr-text-secondary: #6c757d;
            --pr-text-muted: #adb5bd;
            --pr-border: #dee2e6;
            --pr-primary: #2563eb;
            --pr-primary-hover: #1d4ed8;
            --pr-success: #10b981;
            --pr-danger: #ef4444;
            --pr-radius: 8px;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            font-size: 14px;
            line-height: 1.5;
            color: var(--pr-text);
            background: var(--pr-bg);
            border: 1px solid var(--pr-border);
            border-radius: 10px;
        }
        .pr-widget[data-theme="dark"] {
            --pr-bg: #1e1e2e;
            --pr-bg-secondary: #2a2a3e;
            --pr-bg-tertiary: #3a3a4e;
            --pr-text: #e4e4e7;
            --pr-text-secondary: #a1a1aa;
            --pr-text-muted: #71717a;
            --pr-border: #404050;
        }
        body { margin: 0; padding: 0; background: transparent; }
        .pr-widget * { box-sizing: border-box; }
        .pr-header, .pr-footer { display:flex; justify-content:space-between; align-items:center; gap:12px; padding:12px 18px; flex-wrap:wrap; }
        .pr-header { border-bottom:1px solid var(--pr-border); }
        .pr-footer { border-top:1px solid var(--pr-border); font-size:12px; color:var(--pr-text-secondary); }
        .pr-footer a { color:var(--pr-primary); text-decoration:none; }
        .pr-title { font-size:15px; font-weight:600; display:flex; align-items:center; gap:8px; }
        .pr-count { background:var(--pr-bg-tertiary); color:var(--pr-text-secondary); padding:2px 8px; border-radius:12px; font-size:12px; }
        .pr-controls { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
        .pr-select, .pr-input, .pr-textarea { padding:8px 10px; border:1px solid var(--pr-border); border-radius:var(--pr-radius); background:var(--pr-bg); color:var(--pr-text); font-size:13px; font-family:inherit; }
        .pr-textarea { width:100%; min-height:84px; resize:vertical; }
        .pr-btn { padding:6px 12px; border:none; border-radius:var(--pr-radius); font-size:13px; font-weight:500; cursor:pointer; }
        .pr-btn-primary { background:var(--pr-primary); color:#fff; }
        .pr-btn-primary:hover { background:var(--pr-primary-hover); }
        .pr-btn-secondary { background:var(--pr-bg-secondary); color:var(--pr-text); border:1px solid var(--pr-border); }
        .pr-form-container { padding:16px 18px; border-bottom:1px solid var(--pr-border); }
        .pr-toolbar { display:flex; justify-content:space-between; align-items:center; gap:6px; margin-bottom:8px; flex-wrap:wrap; }
        .pr-tabs, .pr-md-tools { display:flex; gap:6px; flex-wrap:wrap; }
        .pr-tab, .pr-tool { padding:3px 9px; border:1px solid var(--pr-border); border-radius:6px; background:transparent; color:var(--pr-text-secondary); cursor:pointer; font-size:12px; }
        .pr-tab.active { background:var(--pr-bg-secondary); color:var(--pr-text); font-weight:600; }
        .pr-preview { padding:10px 12px; border:1px dashed var(--pr-border); border-radius:var(--pr-radius); min-height:64px; background:var(--pr-bg-secondary); }
        .pr-form-footer { display:flex; justify-content:flex-end; gap:8px; margin-top:8px; }
        .pr-pinned-box { background:var(--pr-bg-secondary); border-bottom:1px solid var(--pr-border); padding:10px 18px; }
        .pr-pinned-title { font-size:12px; font-weight:600; color:var(--pr-text-secondary); margin-bottom:6px; text-transform:uppercase; }
        .pr-comment { padding:14px 18px; border-bottom:1px solid var(--pr-border); }
        .pr-comment:last-child { border-bottom:none; }
        .pr-comment.low-score { opacity:0.65; }
        .pr-comment-header { display:flex; align-items:center; gap:8px; margin-bottom:6px; font-size:13px; flex-wrap:wrap; }
        .pr-author { font-weight:600; cursor:pointer; color:var(--pr-text); background:none; border:none; padding:0; font-size:inherit; }
        .pr-author:hover { text-decoration:underline; }
        .pr-badge { font-size:11px; padding:1px 6px; border-radius:10px; background:var(--pr-bg-tertiary); color:var(--pr-text-secondary); }
        .pr-date { color:var(--pr-text-muted); font-size:12px; }
        .pr-body { margin-bottom:8px; word-break:break-word; }
        .pr-body p { margin:0 0 8px; }
        .pr-body img { max-width:100%; border-radius:6px; }
        .pr-body pre { background:var(--pr-bg-secondary); padding:10px; border-radius:6px; overflow-x:auto; }
        .pr-body code { font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:12.5px; }
        .pr-body math[display="block"] { display:block; overflow-x:auto; margin:10px 0; text-align:center; }
        .pr-actions { display:flex; align-items:center; gap:6px; flex-wrap:wrap; }
        .pr-action-btn { padding:3px 9px; border:1px solid var(--pr-border); border-radius:14px; background:var(--pr-bg-secondary); color:var(--pr-text-secondary); font-size:12px; cursor:pointer; }
        .pr-action-btn:disabled { opacity:0.45; cursor:not-allowed; }
        .pr-action-btn.active { border-color:var(--pr-primary); color:var(--pr-primary); font-weight:600; }
        .pr-action-btn.danger { color:var(--pr-danger); }
        .pr-replies { margin-left:26px; margin-top:10px; padding-left:14px; border-left:2px solid var(--pr-border); }
        .pr-empty, .pr-loading, .pr-readonly { padding:24px 18px; text-align:center; color:var(--pr-text-muted); }
        .pr-notification { padding:10px 16px; font-size:13px; border-bottom:1px solid var(--pr-border); }
        .pr-notification-error { background:#fee2e2; color:#991b1b; }
        .pr-auth-box, .pr-drawer { padding:14px 18px; border-bottom:1px solid var(--pr-border); background:var(--pr-bg-secondary); display:flex; flex-direction:column; gap:10px; }
        .pr-row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
    `;

    function getCookie(name) {
        var parts = document.cookie ? document.cookie.split('; ') : [];
        for (var i = 0; i < parts.length; i++) {
            var kv = parts[i].split('=');
            if (kv[0] === name) return decodeURIComponent(kv.slice(1).join('='));
        }
        return '';
    }

    function Remark42API(siteId, pageUrl) {
        this.base = window.location.origin;
        this.siteId = siteId;
        this.pageUrl = pageUrl;
    }

    Remark42API.prototype._url = function (path, query) {
        var params = new URLSearchParams();
        params.set('site', this.siteId);
        if (query) {
            Object.keys(query).forEach(function (k) {
                if (query[k] !== undefined && query[k] !== null && query[k] !== '') {
                    params.set(k, String(query[k]));
                }
            });
        }
        return this.base + path + '?' + params.toString();
    };

    Remark42API.prototype.req = function (method, path, query, body) {
        var headers = {};
        var xsrf = getCookie('XSRF-TOKEN');
        if (xsrf) headers['X-XSRF-TOKEN'] = xsrf;
        var csrf = getCookie('csrftoken');
        if (csrf) headers['X-CSRFToken'] = csrf;
        var opts = { method: method, credentials: 'include', headers: headers };
        if (body instanceof FormData) {
            opts.body = body;
        } else if (body !== undefined) {
            headers['Content-Type'] = 'application/json';
            opts.body = JSON.stringify(Object.assign({ site: this.siteId }, body));
        }
        return fetch(this._url(path, query), opts).then(function (res) {
            var ct = res.headers.get('Content-Type') || '';
            if (!res.ok) {
                return res.text().then(function (txt) {
                    var msg = 'Error ' + res.status;
                    try {
                        var j = JSON.parse(txt);
                        msg = j.error || j.details || msg;
                    } catch (e) {}
                    throw new Error(msg);
                });
            }
            return ct.indexOf('application/json') === 0 ? res.json() : res.text();
        });
    };

    Remark42API.prototype.getConfig = function () { return this.req('GET', '/api/v1/config'); };
    Remark42API.prototype.getComments = function (sort) {
        return this.req('GET', '/api/v1/find', { url: this.pageUrl, format: 'tree', sort: sort });
    };
    Remark42API.prototype.getUserComments = function (userId) {
        return this.req('GET', '/api/v1/comments', { user: userId, limit: 10 });
    };
    Remark42API.prototype.getAuthStatus = function () { return this.req('GET', '/auth/status'); };
    Remark42API.prototype.getUser = function () { return this.req('GET', '/api/v1/user'); };
    Remark42API.prototype.anonLogin = function (name) { return this.req('GET', '/auth/anonymous/login', { user: name, aud: this.siteId }); };
    Remark42API.prototype.emailRequest = function (email, name) { return this.req('GET', '/auth/email/login', { address: email, user: name }); };
    Remark42API.prototype.emailVerify = function (token) { return this.req('GET', '/auth/email/login', { token: token }); };
    Remark42API.prototype.logout = function () { return this.req('GET', '/auth/logout'); };
    Remark42API.prototype.preview = function (text) { return this.req('POST', '/api/v1/preview', {}, { text: text }); };
    Remark42API.prototype.uploadPicture = function (file) {
        var fd = new FormData();
        fd.append('file', file);
        return this.req('POST', '/api/v1/picture', {}, fd);
    };
    Remark42API.prototype.createComment = function (text, pid, title) {
        var payload = { text: text, title: title || '', locator: { site: this.siteId, url: this.pageUrl } };
        if (pid) payload.pid = String(pid);
        return this.req('POST', '/api/v1/comment', {}, payload);
    };
    Remark42API.prototype.updateComment = function (id, text) {
        return this.req('PUT', '/api/v1/comment/' + id, { url: this.pageUrl }, { text: text });
    };
    Remark42API.prototype.deleteComment = function (id) {
        return this.req('PUT', '/api/v1/comment/' + id, { url: this.pageUrl }, { delete: true });
    };
    Remark42API.prototype.vote = function (id, val) {
        return this.req('PUT', '/api/v1/vote/' + id, { url: this.pageUrl, vote: val });
    };
    Remark42API.prototype.adminPin = function (id, pin) {
        return this.req('PUT', '/api/v1/admin/pin/' + id, { url: this.pageUrl, pin: pin ? 1 : 0 });
    };
    Remark42API.prototype.adminDelete = function (id) {
        return this.req('DELETE', '/api/v1/admin/comment/' + id, { url: this.pageUrl });
    };
    Remark42API.prototype.adminVerify = function (uid, v) {
        return this.req('PUT', '/api/v1/admin/verify/' + encodeURIComponent(uid), { verified: v ? 1 : 0 });
    };
    Remark42API.prototype.adminBlock = function (uid, block) {
        return this.req('PUT', '/api/v1/admin/user/' + encodeURIComponent(uid), { block: block ? 1 : 0, ttl: block ? '168h' : undefined });
    };
    Remark42API.prototype.adminReadOnly = function (ro) {
        return this.req('PUT', '/api/v1/admin/readonly', { url: this.pageUrl, ro: ro ? 1 : 0 });
    };

    function Widget(config) {
        this.config = {
            site_id: config.site_id,
            url: config.url || '',
            page_title: config.page_title || '',
            theme: config.theme || 'light',
            no_footer: config.no_footer === 'true',
        };
        this.container = document.getElementById('remark42');
        this.api = new Remark42API(this.config.site_id, this.config.url);
        this.state = {
            loading: true,
            serverConfig: null,
            tree: [],
            info: { count: 0, read_only: false },
            sort: '-active',
            user: null,
            showAuth: false,
            authMode: 'anonymous',
            emailSent: false,
            replyingTo: null,
            editingId: null,
            composers: {
                main: { draft: '', previewMode: false, previewHtml: '' },
                reply: { draft: '', previewMode: false, previewHtml: '' },
                edit: { draft: '', previewMode: false, previewHtml: '' },
            },
            drawerUser: null,
            drawerComments: [],
            error: '',
        };
        this.injectStyles();
        this.listenToParent();
        this.render();
        this.init();
    }

    Widget.prototype.injectStyles = function () {
        if (!document.getElementById('pyremark42-styles')) {
            var style = document.createElement('style');
            style.id = 'pyremark42-styles';
            style.textContent = STYLES;
            document.head.appendChild(style);
        }
    };

    Widget.prototype.reportHeight = function () {
        requestAnimationFrame(function () {
            window.parent.postMessage({ height: document.documentElement.scrollHeight }, '*');
        });
    };

    Widget.prototype.listenToParent = function () {
        var self = this;
        window.addEventListener('message', function (e) {
            var data = e.data;
            if (!data || typeof data !== 'object') return;
            if (typeof data.theme === 'string') {
                self.config.theme = data.theme;
                self.render();
            }
            if (typeof data.title === 'string') {
                self.config.page_title = data.title;
            }
        });
    };

    Widget.prototype.init = function () {
        var self = this;
        Promise.all([
            self.api.getConfig(),
            self.api.getAuthStatus().then(function (st) {
                return st && st.status === 'logged in' ? self.api.getUser().catch(function () { return null; }) : null;
            }),
            self.api.getComments(self.state.sort),
        ]).then(function (res) {
            self.state.serverConfig = res[0];
            self.state.user = res[1];
            self.state.tree = res[2].comments || [];
            self.state.info = res[2].info || { count: 0 };
            self.state.loading = false;
            self.render();
        }).catch(function (err) {
            self.state.error = err.message;
            self.state.loading = false;
            self.render();
        });
    };

    Widget.prototype.refresh = function () {
        var self = this;
        return self.api.getComments(self.state.sort).then(function (data) {
            self.state.tree = data.comments || [];
            self.state.info = data.info || { count: 0 };
            self.render();
        });
    };

    Widget.prototype.esc = function (s) {
        var d = document.createElement('div');
        d.textContent = s == null ? '' : String(s);
        return d.innerHTML;
    };

    Widget.prototype.collectPinned = function (nodes, out) {
        var self = this;
        (nodes || []).forEach(function (n) {
            if (n.comment && n.comment.pin && !n.comment.delete) out.push(n.comment);
            if (n.replies) self.collectPinned(n.replies, out);
        });
        return out;
    };

    Widget.prototype.render = function () {
        var s = this.state;
        var pinned = this.collectPinned(s.tree, []);
        var parts = ['<div class="pr-widget" data-theme="' + this.esc(this.config.theme) + '">'];
        if (s.error) {
            parts.push('<div class="pr-notification pr-notification-error">' + this.esc(s.error) + '</div>');
        }
        parts.push(this.renderHeader());
        if (s.showAuth && !s.user) parts.push(this.renderAuthBox());
        if (s.drawerUser) parts.push(this.renderUserDrawer());
        if (s.loading) {
            parts.push('<div class="pr-loading">Loading comments...</div>');
        } else {
            if (s.info && s.info.read_only) {
                parts.push('<div class="pr-readonly">Comments are read-only for this post.</div>');
            } else if (s.user) {
                parts.push(this.renderComposer(null));
            }
            if (pinned.length) {
                parts.push(this.renderPinned(pinned));
            }
            parts.push(this.renderTree(s.tree));
        }
        if (!this.config.no_footer) {
            parts.push(this.renderFooter());
        }
        parts.push('</div>');
        this.container.innerHTML = parts.join('');
        this.bindEvents();
        this.reportHeight();
    };

    Widget.prototype.renderHeader = function () {
        var s = this.state;
        var count = (s.info && s.info.count) || 0;
        var sortOpts = [
            ['-active', 'Recently active'],
            ['-time', 'Newest'],
            ['+time', 'Oldest'],
            ['-score', 'Best'],
            ['-controversy', 'Controversial'],
        ];
        var optionsHtml = sortOpts.map(function (o) {
            return '<option value="' + o[0] + '"' + (s.sort === o[0] ? ' selected' : '') + '>' + o[1] + '</option>';
        }).join('');

        return '<div class="pr-header">' +
            '<div class="pr-title">Comments <span class="pr-count">' + count + '</span></div>' +
            '<div class="pr-controls">' +
                '<select class="pr-select" data-action="sort">' + optionsHtml + '</select>' +
                (s.user && s.user.admin ?
                    '<button class="pr-btn pr-btn-secondary" data-action="toggle-ro">' +
                    (s.info && s.info.read_only ? 'Enable comments' : 'Read-only') + '</button>' : ''
                ) +
                (s.user ?
                    '<span><strong>' + this.esc(s.user.name) + '</strong></span>' +
                    '<button class="pr-btn pr-btn-secondary" data-action="logout">Sign out</button>' :
                    '<button class="pr-btn pr-btn-primary" data-action="toggle-auth">Sign in</button>'
                ) +
            '</div></div>';
    };

    Widget.prototype.renderPinned = function (pinned) {
        var self = this;
        return '<div class="pr-pinned-box"><div class="pr-pinned-title">Pinned comments</div>' +
            pinned.map(function (c) {
                return '<div style="margin-bottom:6px;"><strong>' + self.esc(c.user.name) + ':</strong> ' + c.text + '</div>';
            }).join('') +
        '</div>';
    };

    Widget.prototype.renderUserDrawer = function () {
        var self = this;
        var s = this.state;
        return '<div class="pr-drawer">' +
            '<div class="pr-row" style="justify-content:space-between;">' +
                '<strong>Recent comments by ' + self.esc(s.drawerUser.name) + '</strong>' +
                '<button class="pr-btn pr-btn-secondary" data-action="close-drawer">Close</button>' +
            '</div>' +
            (s.drawerComments.length ?
                s.drawerComments.map(function (c) {
                    return '<div style="border-top:1px solid var(--pr-border);padding-top:6px;">' +
                        '<div class="pr-date">' + self.esc(new Date(c.time).toLocaleString()) + '</div>' +
                        '<div class="pr-body">' + c.text + '</div></div>';
                }).join('') :
                '<div class="pr-date">No recent comments.</div>'
            ) +
        '</div>';
    };

    Widget.prototype.renderAuthBox = function () {
        var s = this.state;
        var providers = (s.serverConfig && s.serverConfig.auth_providers) || ['email', 'anonymous'];
        var html = '<div class="pr-auth-box"><div class="pr-row">';
        if (providers.indexOf('anonymous') !== -1) {
            html += '<button class="pr-tab' + (s.authMode === 'anonymous' ? ' active' : '') + '" data-action="auth-mode" data-mode="anonymous">Anonymous</button>';
        }
        html += '<button class="pr-tab' + (s.authMode === 'email' ? ' active' : '') + '" data-action="auth-mode" data-mode="email">Email</button>';
        html += '</div>';

        if (s.authMode === 'anonymous') {
            html += '<form class="pr-row" data-form="anon-login">' +
                '<input class="pr-input" name="username" placeholder="Display name (3-64 chars)" required minlength="3" maxlength="64">' +
                '<button class="pr-btn pr-btn-primary" type="submit">Continue</button></form>';
        } else if (!s.emailSent) {
            html += '<form class="pr-row" data-form="email-request">' +
                '<input class="pr-input" name="username" placeholder="Name" required minlength="3">' +
                '<input class="pr-input" name="email" type="email" placeholder="Email" required>' +
                '<button class="pr-btn pr-btn-primary" type="submit">Send token</button></form>';
        } else {
            html += '<form class="pr-row" data-form="email-verify">' +
                '<input class="pr-input" name="token" placeholder="Paste email token" required style="flex:1;">' +
                '<button class="pr-btn pr-btn-primary" type="submit">Verify</button></form>';
        }
        html += '</div>';
        return html;
    };

    Widget.prototype.resetComposer = function (scope, initialText) {
        this.state.composers[scope] = {
            draft: initialText || '',
            previewMode: false,
            previewHtml: '',
        };
    };

    Widget.prototype.findComment = function (nodes, id) {
        for (var i = 0; i < (nodes || []).length; i++) {
            var n = nodes[i];
            if (n.comment && String(n.comment.id) === String(id)) return n.comment;
            var found = this.findComment(n.replies, id);
            if (found) return found;
        }
        return null;
    };

    Widget.prototype.renderComposer = function (pid, editComment) {
        var s = this.state;
        var isEdit = !!editComment;
        var isReply = !isEdit && pid != null;
        var scope = isEdit ? 'edit' : (isReply ? 'reply' : 'main');
        var cs = s.composers[scope];
        var canUpload = s.serverConfig && s.serverConfig.max_image_size > 0 && s.user && s.user.id.indexOf('anonymous_') !== 0;
        var formAttrs = isEdit
            ? 'data-form="edit" data-scope="edit" data-id="' + this.esc(editComment.id) + '"'
            : 'data-form="comment" data-scope="' + scope + '" data-pid="' + (pid || '') + '"';
        var submitLabel = isEdit ? 'Save' : (isReply ? 'Reply' : 'Send');
        var cancelAction = isEdit ? 'cancel-edit' : (isReply ? 'cancel-reply' : '');
        return '<div class="pr-form-container">' +
            '<form ' + formAttrs + '>' +
                '<div class="pr-toolbar">' +
                    '<div class="pr-tabs">' +
                        '<button type="button" class="pr-tab' + (!cs.previewMode ? ' active' : '') + '" data-action="write-tab" data-scope="' + scope + '">Write</button>' +
                        '<button type="button" class="pr-tab' + (cs.previewMode ? ' active' : '') + '" data-action="preview-tab" data-scope="' + scope + '">Preview</button>' +
                    '</div>' +
                    '<div class="pr-md-tools">' +
                        '<button type="button" class="pr-tool" data-md="**" data-scope="' + scope + '"><strong>B</strong></button>' +
                        '<button type="button" class="pr-tool" data-md="*" data-scope="' + scope + '"><em>I</em></button>' +
                        '<button type="button" class="pr-tool" data-md="`" data-scope="' + scope + '">Code</button>' +
                        '<button type="button" class="pr-tool" data-md="> " data-scope="' + scope + '">Quote</button>' +
                        (canUpload ? '<label class="pr-tool" style="cursor:pointer;">Image<input type="file" accept="image/*" data-action="upload-image" data-scope="' + scope + '" style="display:none;"></label>' : '') +
                    '</div>' +
                '</div>' +
                (cs.previewMode ?
                    '<div class="pr-preview pr-body">' + (cs.previewHtml || '<em>Nothing to preview</em>') + '</div>' :
                    '<textarea class="pr-textarea" name="text" data-scope="' + scope + '" placeholder="Write a comment (Markdown supported)..." required>' + this.esc(cs.draft) + '</textarea>'
                ) +
                '<div class="pr-form-footer">' +
                    (cancelAction ? '<button type="button" class="pr-btn pr-btn-secondary" data-action="' + cancelAction + '">Cancel</button>' : '') +
                    '<button type="submit" class="pr-btn pr-btn-primary">' + submitLabel + '</button>' +
                '</div>' +
            '</form></div>';
    };

    Widget.prototype.renderTree = function (nodes) {
        var self = this;
        if (!nodes || !nodes.length) {
            return '<div class="pr-empty">No comments yet.</div>';
        }
        return nodes.map(function (n) { return self.renderNode(n); }).join('');
    };

    Widget.prototype.renderNode = function (node) {
        var self = this;
        var c = node.comment;
        var s = self.state;
        var lowScore = (s.serverConfig && s.serverConfig.low_score) || -5;
        var isOwner = s.user && s.user.id === c.user.id;
        var isAdmin = s.user && s.user.admin;
        var isAnon = s.user && s.user.id.indexOf('anonymous_') === 0;
        var anonVoteAllowed = !!(s.serverConfig && s.serverConfig.anon_vote);
        var isReadOnly = !!(s.info && s.info.read_only);
        var voteDisabledReason = '';
        if (!s.user) voteDisabledReason = 'Sign in to vote';
        else if (isReadOnly) voteDisabledReason = 'Comments are read-only';
        else if (isOwner) voteDisabledReason = 'You cannot vote on your own comment';
        else if (isAnon && !anonVoteAllowed) voteDisabledReason = 'Anonymous voting is disabled';
        var voteAttr = voteDisabledReason ? ' disabled title="' + self.esc(voteDisabledReason) + '"' : '';
        var isEditing = s.editingId === c.id;
        var isReplying = s.replyingTo === c.id;
        var repliesHtml = (node.replies || []).map(function (r) { return self.renderNode(r); }).join('');

        return '<div class="pr-comment' + (c.score <= lowScore ? ' low-score' : '') + '" id="remark42__comment-' + self.esc(c.id) + '">' +
            '<div class="pr-comment-header">' +
                '<button type="button" class="pr-author" data-action="show-user" data-uid="' + self.esc(c.user.id) + '" data-uname="' + self.esc(c.user.name) + '">' + self.esc(c.user.name) + '</button>' +
                (c.user.verified ? '<span class="pr-badge">verified</span>' : '') +
                (c.user.block ? '<span class="pr-badge">blocked</span>' : '') +
                (c.pin ? '<span class="pr-badge">pinned</span>' : '') +
                (c.pending ? '<span class="pr-badge">pending</span>' : '') +
                '<span class="pr-date">' + self.esc(new Date(c.time).toLocaleString()) + '</span>' +
                (c.edit ? '<span class="pr-date">(edited)</span>' : '') +
            '</div>' +
            '<div class="pr-body">' +
                (c.delete ? '<em>Comment deleted</em>' :
                    isEditing ? self.renderComposer(null, c) : c.text
                ) +
            '</div>' +
            (!c.delete ? '<div class="pr-actions">' +
                '<button class="pr-action-btn' + (c.vote === 1 ? ' active' : '') + '" data-action="vote" data-id="' + self.esc(c.id) + '" data-vote="1"' + voteAttr + '>&#9650;</button>' +
                '<span>' + c.score + '</span>' +
                '<button class="pr-action-btn' + (c.vote === -1 ? ' active' : '') + '" data-action="vote" data-id="' + self.esc(c.id) + '" data-vote="-1"' + voteAttr + '>&#9660;</button>' +
                (s.user && !(s.info && s.info.read_only) ? '<button class="pr-action-btn" data-action="reply" data-id="' + self.esc(c.id) + '">Reply</button>' : '') +
                (isOwner ? '<button class="pr-action-btn" data-action="edit" data-id="' + self.esc(c.id) + '">Edit</button>' : '') +
                (isOwner ? '<button class="pr-action-btn" data-action="delete" data-id="' + self.esc(c.id) + '">Delete</button>' : '') +
                (isAdmin ? '<button class="pr-action-btn" data-action="admin-pin" data-id="' + self.esc(c.id) + '" data-pin="' + (c.pin ? '0' : '1') + '">' + (c.pin ? 'Unpin' : 'Pin') + '</button>' : '') +
                (isAdmin ? '<button class="pr-action-btn" data-action="admin-verify" data-uid="' + self.esc(c.user.id) + '" data-v="' + (c.user.verified ? '0' : '1') + '">' + (c.user.verified ? 'Unverify' : 'Verify') + '</button>' : '') +
                (isAdmin && !isOwner ? '<button class="pr-action-btn danger" data-action="admin-block" data-uid="' + self.esc(c.user.id) + '" data-b="' + (c.user.block ? '0' : '1') + '">' + (c.user.block ? 'Unblock' : 'Block') + '</button>' : '') +
                (isAdmin && !isOwner ? '<button class="pr-action-btn danger" data-action="admin-delete" data-id="' + self.esc(c.id) + '">Remove</button>' : '') +
            '</div>' : '') +
            (isReplying ? self.renderComposer(c.id) : '') +
            (repliesHtml ? '<div class="pr-replies">' + repliesHtml + '</div>' : '') +
        '</div>';
    };

    Widget.prototype.renderFooter = function () {
        var site = encodeURIComponent(this.config.site_id);
        var url = encodeURIComponent(this.config.url);
        var rssPost = this.api.base + '/api/v1/rss/post?site=' + site + '&url=' + url;
        var rssSite = this.api.base + '/api/v1/rss/site?site=' + site;
        var exportUrl = this.api.base + '/api/v1/userdata?site=' + site;
        return '<div class="pr-footer">' +
            '<div class="pr-row">' +
                '<a href="' + rssPost + '" target="_blank">RSS Thread</a>' +
                '<a href="' + rssSite + '" target="_blank">RSS Site</a>' +
                (this.state.user ? '<a href="' + exportUrl + '" target="_blank">Export my data</a>' : '') +
            '</div>' +
            '<span>Powered by PyRemark42</span>' +
        '</div>';
    };

    Widget.prototype.bindEvents = function () {
        var self = this;
        var sortEl = self.container.querySelector('[data-action="sort"]');
        if (sortEl) {
            sortEl.addEventListener('change', function (e) {
                self.state.sort = e.target.value;
                self.refresh();
            });
        }
        self.container.querySelectorAll('textarea[data-scope]').forEach(function (ta) {
            ta.addEventListener('input', function (e) {
                var scope = ta.dataset.scope;
                if (self.state.composers[scope]) {
                    self.state.composers[scope].draft = e.target.value;
                }
            });
        });
        self.container.querySelectorAll('[data-md]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var scope = btn.dataset.scope || 'main';
                var cs = self.state.composers[scope];
                var tok = btn.dataset.md;
                if (tok === '> ') {
                    cs.draft = (cs.draft ? cs.draft + '\n' : '') + '> ';
                } else {
                    cs.draft = (cs.draft || '') + tok + 'text' + tok;
                }
                cs.previewMode = false;
                self.render();
            });
        });
        self.container.querySelectorAll('input[data-action="upload-image"]').forEach(function (uploadInput) {
            uploadInput.addEventListener('change', function (e) {
                var scope = uploadInput.dataset.scope || 'main';
                var cs = self.state.composers[scope];
                var file = e.target.files && e.target.files[0];
                if (!file) return;
                self.api.uploadPicture(file).then(function (res) {
                    var imgUrl = self.api.base + '/api/v1/picture/' + res.id;
                    cs.draft = (cs.draft ? cs.draft + '\n' : '') + '![' + file.name + '](' + imgUrl + ')';
                    cs.previewMode = false;
                    self.render();
                }).catch(function (err) { self.state.error = err.message; self.render(); });
            });
        });
        self.container.querySelectorAll('button[data-action]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var act = btn.dataset.action;
                self.state.error = '';
                if (act === 'toggle-auth') { self.state.showAuth = !self.state.showAuth; self.render(); }
                else if (act === 'auth-mode') { self.state.authMode = btn.dataset.mode; self.state.emailSent = false; self.render(); }
                else if (act === 'logout') { self.api.logout().then(function () { self.state.user = null; self.refresh(); }); }
                else if (act === 'reply') {
                    self.state.replyingTo = btn.dataset.id;
                    self.state.editingId = null;
                    self.resetComposer('reply', '');
                    self.render();
                } else if (act === 'cancel-reply') {
                    self.state.replyingTo = null;
                    self.resetComposer('reply', '');
                    self.render();
                } else if (act === 'edit') {
                    var target = self.findComment(self.state.tree, btn.dataset.id);
                    self.state.editingId = btn.dataset.id;
                    self.state.replyingTo = null;
                    self.resetComposer('edit', target ? (target.orig || target.text) : '');
                    self.render();
                } else if (act === 'cancel-edit') {
                    self.state.editingId = null;
                    self.resetComposer('edit', '');
                    self.render();
                } else if (act === 'close-drawer') { self.state.drawerUser = null; self.state.drawerComments = []; self.render(); }
                else if (act === 'show-user') {
                    self.api.getUserComments(btn.dataset.uid).then(function (res) {
                        self.state.drawerUser = { id: btn.dataset.uid, name: btn.dataset.uname };
                        self.state.drawerComments = res.comments || [];
                        self.render();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'write-tab') {
                    var wScope = btn.dataset.scope || 'main';
                    self.state.composers[wScope].previewMode = false;
                    self.render();
                } else if (act === 'preview-tab') {
                    var pScope = btn.dataset.scope || 'main';
                    var pcs = self.state.composers[pScope];
                    if (!pcs.draft || !pcs.draft.trim()) {
                        pcs.previewHtml = '';
                        pcs.previewMode = true;
                        self.render();
                        return;
                    }
                    self.api.preview(pcs.draft).then(function (html) {
                        pcs.previewHtml = html;
                        pcs.previewMode = true;
                        self.render();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'vote') {
                    self.api.vote(btn.dataset.id, btn.dataset.vote).then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'delete') {
                    self.api.deleteComment(btn.dataset.id).then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'admin-pin') {
                    self.api.adminPin(btn.dataset.id, btn.dataset.pin === '1').then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'admin-delete') {
                    self.api.adminDelete(btn.dataset.id).then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'admin-verify') {
                    self.api.adminVerify(btn.dataset.uid, btn.dataset.v === '1').then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'admin-block') {
                    self.api.adminBlock(btn.dataset.uid, btn.dataset.b === '1').then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (act === 'toggle-ro') {
                    var nextRo = !(self.state.info && self.state.info.read_only);
                    self.api.adminReadOnly(nextRo).then(function () { return self.refresh(); })
                        .catch(function (err) { self.state.error = err.message; self.render(); });
                }
            });
        });
        self.container.querySelectorAll('form[data-form]').forEach(function (form) {
            form.addEventListener('submit', function (e) {
                e.preventDefault();
                var kind = form.dataset.form;
                self.state.error = '';
                if (kind === 'anon-login') {
                    self.api.anonLogin(form.username.value.trim()).then(function () {
                        return self.api.getUser();
                    }).then(function (u) {
                        self.state.user = u;
                        self.state.showAuth = false;
                        return self.refresh();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (kind === 'email-request') {
                    self.api.emailRequest(form.email.value.trim(), form.username.value.trim()).then(function () {
                        self.state.emailSent = true;
                        self.render();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (kind === 'email-verify') {
                    self.api.emailVerify(form.token.value.trim()).then(function () {
                        return self.api.getUser();
                    }).then(function (u) {
                        self.state.user = u;
                        self.state.showAuth = false;
                        self.state.emailSent = false;
                        return self.refresh();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (kind === 'comment') {
                    var pid = form.dataset.pid || '';
                    var cScope = form.dataset.scope || (pid ? 'reply' : 'main');
                    var text = form.text ? form.text.value : self.state.composers[cScope].draft;
                    self.api.createComment(text, pid, self.config.page_title).then(function () {
                        self.resetComposer(cScope, '');
                        if (pid) self.state.replyingTo = null;
                        return self.refresh();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                } else if (kind === 'edit') {
                    var editText = form.text ? form.text.value : self.state.composers.edit.draft;
                    self.api.updateComment(form.dataset.id, editText).then(function () {
                        self.state.editingId = null;
                        self.resetComposer('edit', '');
                        return self.refresh();
                    }).catch(function (err) { self.state.error = err.message; self.render(); });
                }
            });
        });
    };

    function boot() {
        var cfg = window.remark_config;
        if (cfg && cfg.site_id) {
            window.PyRemark42 = new Widget(cfg);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
