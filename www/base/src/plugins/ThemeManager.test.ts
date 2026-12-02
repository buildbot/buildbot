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

import {describe, expect, it} from 'vitest';
import {Config, ThemeConfig} from 'buildbot-ui';
import {globalSettings} from './GlobalSettings';
import {initializeGlobalSetup} from './GlobalSetup';
import {resolveTheme} from './ThemeManager';

describe('ThemeManager', () => {
  it('loads the selected theme stylesheet, its built-in base and Bootstrap color mode', () => {
    const root = document.documentElement;
    const originalAttributes = {
      'data-bs-theme': root.getAttribute('data-bs-theme'),
    };
    const baseLink = document.createElement('link');
    baseLink.id = 'bb-theme-base';
    baseLink.setAttribute('href', 'themes/builtin/light.css');
    document.head.appendChild(baseLink);
    const link = document.createElement('link');
    link.id = 'bb-theme';
    document.head.appendChild(link);

    try {
      initializeGlobalSetup({
        themes: [
          {name: 'dark', color_scheme: 'dark'},
          {name: 'green', color_scheme: 'dark'},
          {name: 'light', color_scheme: 'light'},
        ],
      } as Config);
      expect(root.getAttribute('data-bs-theme')).toEqual('light');
      expect(baseLink.getAttribute('href')).toEqual('themes/builtin/light.css');
      expect(link.getAttribute('href')).toEqual('themes/light.css');

      globalSettings.setSetting('Appearance.theme', 'green');
      expect(root.getAttribute('data-bs-theme')).toEqual('dark');
      expect(baseLink.getAttribute('href')).toEqual('themes/builtin/dark.css');
      expect(link.getAttribute('href')).toEqual('themes/green.css');

      globalSettings.setSetting('Appearance.theme', 'Dark');
      expect(baseLink.getAttribute('href')).toEqual('themes/builtin/dark.css');
      expect(link.getAttribute('href')).toEqual('themes/dark.css');
      expect(globalSettings.getChoiceComboSetting('Appearance.theme')).toEqual('Dark');

      globalSettings.setSetting('Appearance.theme', 'removed');
      expect(root.getAttribute('data-bs-theme')).toEqual('light');
      expect(baseLink.getAttribute('href')).toEqual('themes/builtin/light.css');
      expect(link.getAttribute('href')).toEqual('themes/light.css');
      // kept so the theme applies again once it is back
      expect(globalSettings.getChoiceComboSetting('Appearance.theme')).toEqual('removed');
    } finally {
      globalSettings.setSetting('Appearance.theme', 'light');
      baseLink.remove();
      link.remove();
      for (const [name, value] of Object.entries(originalAttributes)) {
        if (value === null) {
          root.removeAttribute(name);
        } else {
          root.setAttribute(name, value);
        }
      }
    }
  });

  it('falls back to the light theme the master sent', () => {
    const light: ThemeConfig = {name: 'light', color_scheme: 'dark'};
    expect(resolveTheme([{name: 'dark', color_scheme: 'dark'}, light], 'removed')).toBe(light);
  });

  it('falls back to the built-in light theme when the master sent none', () => {
    expect(resolveTheme([], 'removed')).toEqual({name: 'light', color_scheme: 'light'});
  });
});
