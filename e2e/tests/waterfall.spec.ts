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

import {expect, test} from '@playwright/test';

test('waterfall scrolls only when needed and keeps the last builder label visible', async ({page}) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      'settings',
      JSON.stringify({Waterfall: {show_builders_without_builds: true, min_column_width_waterfall: 100}}),
    );
  });
  const name = 'zzz-long-builder-name-at-the-right-edge-of-the-waterfall';
  await page.route(/\/api\/v2\/builders(?:\?|$)/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.builders.at(-1).name = name;
    await route.fulfill({response, json});
  });

  await page.setViewportSize({width: 1800, height: 800});
  await page.goto('/#/waterfall');
  const waterfall = page.locator('.bb-waterfall-view');
  const label = waterfall.locator('.axis.x text').last();
  await expect(label).toHaveText(name);
  const overflow = () => waterfall.evaluate((el) => el.scrollWidth - el.clientWidth);
  await expect.poll(overflow).toBe(0);

  await page.setViewportSize({width: 600, height: 800});
  await expect.poll(overflow).toBeGreaterThan(0);
  await waterfall.evaluate((el) => {
    el.scrollLeft = el.scrollWidth;
  });
  await expect.poll(() =>
    label.evaluate((text) => {
      const bounds = text.getBoundingClientRect();
      const svg = text.closest('svg')!.getBoundingClientRect();
      const view = text.closest('.bb-waterfall-view')!.getBoundingClientRect();
      return bounds.right <= Math.min(svg.right, view.right) && bounds.top >= svg.top;
    }),
  ).toBe(true);
});
