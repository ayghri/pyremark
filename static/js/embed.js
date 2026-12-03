/**
 * PyRemark42 - Embed Script (runs in the host page)
 *
 * Compatible with Remark42's embed.ts contract:
 *   - Reads window.remark_config (host, site_id, url, theme ('light'|'dark'|'auto'), node, locale, ...)
 *   - Creates <iframe> pointing to {host}/web/iframe.html?{params}
 *   - Handles postMessage (height, scrollTo, inited)
 *   - Exposes window.REMARK42.createInstance(), changeTheme(), destroy()
 */
(function () {
    'use strict';

    var DARK_SCHEME_QUERY = '(prefers-color-scheme: dark)';

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    function resolveTheme(theme) {
        if (theme !== 'auto') return theme || 'light';
        return window.matchMedia && window.matchMedia(DARK_SCHEME_QUERY).matches ? 'dark' : 'light';
    }

    function init() {
        window.REMARK42 = window.REMARK42 || {};
        window.REMARK42.createInstance = createInstance;
        try {
            if ((window.remark_config && window.remark_config.node) || document.getElementById('remark42')) {
                createInstance(window.remark_config);
            }
        } finally {
            window.dispatchEvent(new Event('REMARK42::ready'));
        }
    }

    function createInstance(config) {
        if (!config) throw new Error('PyRemark42: config object is undefined.');
        if (!config.site_id) throw new Error('PyRemark42: site_id is required.');
        if (!config.host) throw new Error('PyRemark42: host is required.');

        var root = config.node || document.getElementById(config.node_id || 'remark42');
        if (!root) throw new Error('PyRemark42: root node not found.');

        config.url = (config.url || (window.location.origin + window.location.pathname)).split('#')[0];

        var iframe = createIframe(config);
        root.appendChild(iframe);

        var darkScheme = window.matchMedia ? window.matchMedia(DARK_SCHEME_QUERY) : null;

        window.addEventListener('message', handleMessage);
        window.addEventListener('hashchange', handleHashChange);
        document.addEventListener('click', handleClickOutside);
        if (darkScheme && darkScheme.addEventListener) {
            darkScheme.addEventListener('change', handleSchemeChange);
        }

        var titleEl = document.querySelector('title');
        var titleObserver = null;
        if (titleEl && window.MutationObserver) {
            titleObserver = new MutationObserver(function () {
                postToIframe({ title: document.title });
            });
            titleObserver.observe(titleEl, { subtree: true, characterData: true, childList: true });
        }

        function applyTheme() {
            var resolved = resolveTheme(config.theme || 'light');
            iframe.style.colorScheme = resolved;
            postToIframe({ theme: resolved });
        }

        function handleSchemeChange() {
            if (config.theme === 'auto') {
                applyTheme();
            }
        }

        function handleMessage(event) {
            if (event.source !== iframe.contentWindow) return;
            var data = event.data;
            if (!data || typeof data !== 'object' || Array.isArray(data)) return;

            if (typeof data.height === 'number') {
                iframe.style.height = data.height + 'px';
            }

            if (typeof data.scrollTo === 'number') {
                var iframeTop = iframe.getBoundingClientRect().top + window.pageYOffset;
                window.scrollTo(window.pageXOffset, data.scrollTo + iframeTop);
            }

            if (data.inited === true) {
                postToIframe({ hash: window.location.hash });
                postToIframe({ title: document.title });
                applyTheme();
            }
        }

        function handleHashChange(evt) {
            var url = new URL(evt.newURL);
            postToIframe({ hash: url.hash });
        }

        function handleClickOutside(evt) {
            if (!iframe.contains(evt.target)) {
                postToIframe({ clickOutside: true });
            }
        }

        function postToIframe(data) {
            if (iframe.contentWindow) {
                iframe.contentWindow.postMessage(data, config.host.replace(/\/$/, ''));
            }
        }

        function changeTheme(theme) {
            config.theme = theme;
            applyTheme();
        }

        function destroy() {
            window.removeEventListener('message', handleMessage);
            window.removeEventListener('hashchange', handleHashChange);
            document.removeEventListener('click', handleClickOutside);
            if (darkScheme && darkScheme.removeEventListener) {
                darkScheme.removeEventListener('change', handleSchemeChange);
            }
            if (titleObserver) titleObserver.disconnect();
            iframe.remove();
        }

        window.REMARK42.changeTheme = changeTheme;
        window.REMARK42.destroy = function () {
            destroy();
            delete window.REMARK42.changeTheme;
            delete window.REMARK42.destroy;
        };

        return { changeTheme: changeTheme, destroy: destroy };
    }

    function createIframe(config) {
        var iframe = document.createElement('iframe');
        var host = config.host.replace(/\/$/, '');
        var resolvedTheme = resolveTheme(config.theme || 'light');

        var params = [
            ['site_id', config.site_id],
            ['url', config.url],
            ['theme', resolvedTheme],
        ];
        if (config.locale) params.push(['locale', config.locale]);
        if (config.page_title) params.push(['page_title', config.page_title]);
        if (config.max_shown_comments) params.push(['max_shown_comments', String(config.max_shown_comments)]);
        if (config.simple_view) params.push(['simple_view', 'true']);
        if (config.no_footer) params.push(['no_footer', 'true']);

        var query = params.map(function (p) {
            return encodeURIComponent(p[0]) + '=' + encodeURIComponent(p[1]);
        }).join('&');

        iframe.src = host + '/web/iframe.html?' + query;

        var namePayload = {};
        if (config.__colors__) namePayload.__colors__ = config.__colors__;
        if (config.__dark_colors__) namePayload.__dark_colors__ = config.__dark_colors__;
        if (Object.keys(namePayload).length) {
            iframe.name = JSON.stringify(namePayload);
        }

        iframe.setAttribute('frameborder', '0');
        iframe.setAttribute('allowtransparency', 'true');
        iframe.setAttribute('scrolling', 'no');
        iframe.setAttribute('tabindex', '0');
        iframe.setAttribute('title', 'Comments | PyRemark42');

        iframe.style.cssText = [
            'width:100%',
            'border:none',
            'padding:0',
            'margin:0',
            'overflow:hidden',
            'color-scheme:' + resolvedTheme,
            'display:block',
            'min-height:60px',
        ].join(';');

        return iframe;
    }
})();
