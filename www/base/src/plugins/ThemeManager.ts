/*
  This file is part of Buildbot.  Buildbot is free software: you can
  redistribute it and/or modify it under the terms of the GNU General Public
  License as published by the Free Software Foundation, version 2.

  This program is distributed in the hope that it will be useful, but WITHOUT
  ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
  FOR A PARTICULAR PURPOSE.  See the GNU General Public License for more
  details.

  You should have received a copy of the GNU General Public License along with
  this program; if not, write to the Free Software Foundation, Inc., 51
  Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.

  Copyright Buildbot Team Members
*/

import {buildbotSetupPlugin} from 'buildbot-plugin-support';
import {Config, ThemeConfig} from 'buildbot-ui';
import {globalSettings} from './GlobalSettings';
import {autorun} from 'mobx';

// Portal overrides for elements rendered outside #root (tooltips, popovers, modals).
// Injected as a runtime <style> tag appended to <head> so it loads after all other
// stylesheets (including the ui package's bundled Bootstrap CSS).
const portalOverrides = `
.tooltip .tooltip-inner {
  background-color: var(--bb-background-color) !important;
  color: var(--bb-text-color) !important;
}
.tooltip .arrow::before {
  border-top-color: var(--bb-background-color) !important;
}
.tooltip.bs-tooltip-bottom .arrow::before {
  border-bottom-color: var(--bb-background-color) !important;
}
.tooltip.bs-tooltip-left .arrow::before {
  border-left-color: var(--bb-background-color) !important;
}
.tooltip.bs-tooltip-right .arrow::before {
  border-right-color: var(--bb-background-color) !important;
}
.tooltip .card {
  background-color: var(--bb-background-color) !important;
  border-color: var(--bb-card-border-color) !important;
  color: var(--bb-text-color) !important;
}
.tooltip .card-header {
  background-color: var(--bb-card-bg-color) !important;
  border-bottom-color: var(--bb-card-border-color) !important;
  color: var(--bb-text-color) !important;
}
.tooltip .list-group-item {
  background-color: var(--bb-background-color) !important;
  border-color: var(--bb-card-border-color) !important;
  color: var(--bb-text-color) !important;
}
.popover {
  background-color: var(--bb-background-color) !important;
  border-color: var(--bb-border-color) !important;
  color: var(--bb-text-color) !important;
}
.popover-header {
  background-color: var(--bb-card-bg-color) !important;
  border-bottom-color: var(--bb-border-color) !important;
  color: var(--bb-text-color) !important;
}
.popover-body {
  color: var(--bb-text-color) !important;
}
`;

let portalStyleElement: HTMLStyleElement | null = null;

function ensurePortalOverrides() {
  if (portalStyleElement) return;
  portalStyleElement = document.createElement('style');
  portalStyleElement.textContent = portalOverrides;
  document.head.appendChild(portalStyleElement);
}

const defaultTheme: ThemeConfig = {name: 'light', color_scheme: 'light'};

export function resolveTheme(themes: ThemeConfig[], name: string) {
  return themes.find((theme) => theme.name === name) ?? defaultTheme;
}

function setStylesheet(id: string, href: string) {
  const link = document.getElementById(id);
  if (link === null || link.getAttribute('href') === href) {
    return Promise.resolve();
  }
  return new Promise<void>((resolve) => {
    link.addEventListener('load', () => resolve(), {once: true});
    link.addEventListener('error', () => resolve(), {once: true});
    link.setAttribute('href', href);
  });
}

let stylesheetsLoaded: Promise<unknown> = Promise.resolve();

export function waitForThemeStylesheets() {
  return stylesheetsLoaded;
}

function applyTheme(theme: ThemeConfig) {
  const root = document.documentElement;
  root.setAttribute('data-bs-theme', theme.color_scheme);
  // the built-in theme of the same color scheme provides the variables the theme does not declare
  stylesheetsLoaded = Promise.all([
    setStylesheet('bb-theme-base', `themes/builtin/${theme.color_scheme}.css`),
    setStylesheet('bb-theme', `themes/${theme.name}.css`),
  ]);
  ensurePortalOverrides();
}

buildbotSetupPlugin((reg, config: Config) => {
  reg.registerSettingGroup({
    name: 'Appearance',
    caption: 'Appearance settings',
    items: [
      {
        type: 'choice_combo',
        name: 'theme',
        caption: 'Theme',
        choices: config.themes.map((theme) => theme.name),
        defaultValue: defaultTheme.name,
      },
    ],
  });

  autorun(() => {
    const theme = globalSettings.getChoiceComboSetting('Appearance.theme');
    if (theme) {
      applyTheme(resolveTheme(config.themes, theme));
    }
  });
});
