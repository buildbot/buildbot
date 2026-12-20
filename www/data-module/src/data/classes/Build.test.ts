/*
  This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the
  MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/.

  Copyright Buildbot Team Members
*/

import {describe, expect, it} from 'vitest';
import {Build} from './Build';
import {EmptyDataAccessor} from '../DataAccessor';

describe('Build', () => {
  const buildData = (properties?: {[key: string]: any}) => ({
    buildid: 1,
    number: 57,
    builderid: 2,
    state_string: 'building',
    results: null,
    complete: false,
    ...(properties !== undefined ? {properties} : {}),
  });

  it('has no properties when created without them', () => {
    const build = new Build(new EmptyDataAccessor(), buildData());
    expect(build.properties).toEqual({});
  });

  it('keeps its properties when an update has none', () => {
    const build = new Build(new EmptyDataAccessor(), buildData({branch: ['main', 'source']}));
    // Updates from the websocket carry an empty properties dict.
    build.update({...buildData({}), state_string: 'build finished', complete: true});
    expect(build.state_string).toEqual('build finished');
    expect(build.properties).toEqual({branch: ['main', 'source']});

    build.update(buildData());
    expect(build.properties).toEqual({branch: ['main', 'source']});
  });

  it('merges the properties of an update into its own', () => {
    const build = new Build(
      new EmptyDataAccessor(),
      buildData({branch: ['main', 'source'], status: ['old', 'step']}),
    );
    build.update(buildData({status: ['new', 'step'], other: [1, 'step']}));
    expect(build.properties).toEqual({
      branch: ['main', 'source'],
      status: ['new', 'step'],
      other: [1, 'step'],
    });
  });
});
