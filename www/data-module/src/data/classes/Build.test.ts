/*
  This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the
  MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

  Copyright Buildbot Team Members
*/

import {describe, expect, it} from 'vitest';
import {EmptyDataAccessor} from '../DataAccessor';
import {DataCollection} from '../DataCollection';
import {MockWebSocket} from '../MockWebSocket';
import {WebSocketClient} from '../WebSocketClient';
import {Build, buildDescriptor} from './Build';

describe('Build', () => {
  function createCollection() {
    const c = new DataCollection<Build>();
    c.open(
      'builds',
      {property: ['branch']},
      new EmptyDataAccessor(),
      buildDescriptor,
      new WebSocketClient('url', (_) => new MockWebSocket()),
    );
    return c;
  }

  it('keeps the requested properties when an event arrives', () => {
    const c = createCollection();
    c.initial([
      {buildid: 1, state_string: 'running step 1', properties: {branch: ['main', 'Build']}},
    ]);

    c.listener({
      k: 'builds/1/update',
      m: {buildid: 1, state_string: 'running step 2', properties: {}},
    });

    expect(c.array[0].state_string).toEqual('running step 2');
    expect(c.array[0].properties).toEqual({branch: ['main', 'Build']});
  });

  it('takes the properties of an update that has some', () => {
    const c = createCollection();
    c.initial([{buildid: 1, properties: {branch: ['main', 'Build']}}]);

    c.put({buildid: 1, properties: {branch: ['stable', 'Build']}});

    expect(c.array[0].properties).toEqual({branch: ['stable', 'Build']});
  });

  it('has empty properties when created without any', () => {
    const c = createCollection();
    c.initial([{buildid: 1}]);

    expect(c.array[0].properties).toEqual({});
  });
});
