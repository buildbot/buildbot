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

import {beforeEach, describe, expect, it, vi} from 'vitest';
import {Build, Builder, IDataAccessor, SUCCESS} from 'buildbot-data-js';
import {Visualizer} from './Visualizer';

describe('Visualizer', () => {
  let visualizer: Visualizer;
  let root: HTMLDivElement;
  let builds: Build[];
  let buildNodes: SVGGElement[];
  const setHoveredBuildId = vi.fn();

  beforeEach(() => {
    setHoveredBuildId.mockClear();
    root = document.createElement('div');
    root.innerHTML = `
      <div class="header"><div class="header-content"></div></div>
      <div class="content"><div class="inner-content"><div class="svg-container"></div></div></div>
    `;
    // jsdom does not implement SVG layout.
    Object.defineProperty(SVGElement.prototype, 'getBBox', {
      value: () => ({x: 0, y: 0, width: 0, height: 0}),
      configurable: true,
    });

    visualizer = new Visualizer(setHoveredBuildId, 40, false, {
      margin: {top: 20, right: 20, bottom: 20, left: 100},
      gap: 10,
    });
    visualizer.onViewConfigMaybeUpdate(
      root,
      root.querySelector('.header'),
      root.querySelector('.header-content'),
      root.querySelector('.content'),
      root.querySelector('.inner-content'),
      root.querySelector('.svg-container'),
      800,
      1,
    );

    const accessor = undefined as unknown as IDataAccessor;
    const builders = [1, 2].map(
      (id) => new Builder(accessor, {builderid: id, name: `builder${id}`, tags: []}),
    );
    builds = builders.map(
      (builder) =>
        new Build(accessor, {
          buildid: builder.builderid,
          builderid: builder.builderid,
          number: 1,
          started_at: 1000,
          complete_at: 1100,
          complete: true,
          results: SUCCESS,
        }),
    );
    visualizer.onData(
      builders,
      [{minTime: 1000, maxTime: 1100}],
      new Map(builds.map((build) => [build.builderid, [build]])),
    );
    buildNodes = Array.from(root.querySelectorAll<SVGGElement>('.build'));
  });

  it('keeps one tooltip when mouseover fires again for the same build', () => {
    const node = buildNodes[0];
    node.dispatchEvent(new MouseEvent('mouseover'));
    const tooltip = node.querySelector('.svg-tooltip');
    const content = visualizer.hoveredBuildTooltip!;
    content.append('text').text('build step');

    node.dispatchEvent(new MouseEvent('mouseover'));
    node.dispatchEvent(new MouseEvent('mouseover'));

    expect(root.querySelectorAll('.svg-tooltip')).toHaveLength(1);
    expect(node.querySelector('.svg-tooltip')).toBe(tooltip);
    expect(visualizer.hoveredBuildTooltip).toBe(content);
    expect(tooltip?.textContent).toBe('build step');
    expect(setHoveredBuildId).toHaveBeenCalledExactlyOnceWith(builds[0].buildid);

    node.dispatchEvent(new MouseEvent('mousemove', {clientX: 25, clientY: 30}));
    expect(tooltip?.getAttribute('transform')).toBe('translate(25, 30)');
  });

  it('removes the previous tooltip if its build did not receive mouseout', () => {
    buildNodes[0].dispatchEvent(new MouseEvent('mouseover'));
    buildNodes[1].dispatchEvent(new MouseEvent('mouseover'));

    expect(root.querySelectorAll('.svg-tooltip')).toHaveLength(1);
    expect(buildNodes[0].querySelector('.svg-tooltip')).toBeNull();
    expect(buildNodes[1].querySelector('.svg-tooltip')).not.toBeNull();
    expect(visualizer.hoveredBuild).toBe(builds[1]);
    expect(setHoveredBuildId).toHaveBeenLastCalledWith(builds[1].buildid);
  });

  it('clears the tooltip on mouseout and shows it again on reentry', () => {
    const node = buildNodes[0];
    node.dispatchEvent(new MouseEvent('mouseover'));
    node.dispatchEvent(new MouseEvent('mouseout'));

    expect(root.querySelectorAll('.svg-tooltip')).toHaveLength(0);
    expect(visualizer.hoveredBuild).toBeNull();
    expect(visualizer.hoveredBuildTooltip).toBeNull();
    expect(visualizer.extraTicks).toEqual([]);
    expect(setHoveredBuildId).toHaveBeenLastCalledWith(null);

    node.dispatchEvent(new MouseEvent('mouseover'));

    expect(root.querySelectorAll('.svg-tooltip')).toHaveLength(1);
    expect(visualizer.hoveredBuild).toBe(builds[0]);
    expect(setHoveredBuildId).toHaveBeenLastCalledWith(builds[0].buildid);
  });
});
