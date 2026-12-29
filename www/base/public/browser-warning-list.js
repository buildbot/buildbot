// this file is not transpiled and included directly to index.html because we must show the browser
// warning even on ancient browsers. The browser list must match the ES2022 build.target in the vite
// configs, as vite maps it to browsers (chrome94, edge94, firefox93, safari16.4, opera80). Vite
// injects no polyfills, so runtime APIs used by the code must fit this list too.
outdatedBrowserRework({
    browserSupport: {
        'Chrome': 94, // Includes Chrome for mobile devices
        'Chromium': 94, // same as Chrome, but needs to be listed explicitly
                        // (https://github.com/mikemaccana/outdated-browser-rework/issues/49)
        'Edge': 94,
        'Safari': {major: 16, minor: 4},
        'Mobile Safari': {major: 16, minor: 4},
        'Firefox': 93,
        'Opera': 80,
        'IE': false
    },
    requireChromeOnAndroid: false,
    isUnknownBrowserOK: true,
});
