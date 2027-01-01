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

import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';
import {render} from '@testing-library/react';
import {MemoryRouter} from 'react-router-dom';
import axios from 'axios';
import MockAdapter from 'axios-mock-adapter';
import {
  CANCELLED,
  DataClient,
  DataClientContext,
  RestClient,
  SKIPPED,
  WebSocketClient,
} from 'buildbot-data-js';
import {BuildRequestSummary} from './BuildRequestSummary';

describe('BuildRequestSummary', () => {
  let mock: MockAdapter;

  beforeEach(() => {
    mock = new MockAdapter(axios);
  });

  afterEach(() => {
    mock.restore();
    vi.restoreAllMocks();
  });

  it.each([
    {name: 'pending', complete: false, results: -1, text: '...', cls: 'PENDING', waiting: true},
    {
      name: 'skipped',
      complete: true,
      results: SKIPPED,
      text: 'SKIPPED',
      cls: 'SKIPPED',
      waiting: false,
    },
    {
      name: 'cancelled',
      complete: true,
      results: CANCELLED,
      text: 'CANCELLED',
      cls: 'CANCELLED',
      waiting: false,
    },
  ])('$name request without builds', async ({complete, results, text, cls, waiting}) => {
    const url = 'http://localhost/api/';
    mock.onGet(`${url}buildrequests/11`).reply(200, {
      buildrequests: [{buildrequestid: 11, builderid: 1, buildsetid: 2, complete, results}],
    });
    mock.onGet(`${url}buildrequests/11/builds`).reply(200, {builds: []});
    mock.onGet(`${url}buildsets/2`).reply(200, {buildsets: [{bsid: 2, reason: 'triggered'}]});
    mock.onGet(`${url}builders/1`).reply(200, {builders: [{builderid: 1, name: 'builder1'}]});

    const webSocketClient = new WebSocketClient('url', () => ({}) as WebSocket);
    vi.spyOn(webSocketClient, 'subscribe').mockResolvedValue(undefined);
    vi.spyOn(webSocketClient, 'unsubscribe').mockResolvedValue(undefined);

    const {container, findByText, queryByText} = render(
      <DataClientContext.Provider value={new DataClient(new RestClient(url), webSocketClient)}>
        <MemoryRouter>
          <BuildRequestSummary buildrequestid="11" />
        </MemoryRouter>
      </DataClientContext.Provider>,
    );

    const badge = await findByText(text);
    expect(badge.className).toContain(`results_${cls}`);
    expect(container.querySelector('.card')!.className).toContain(`results_${cls}`);
    expect(queryByText('waiting for available worker and locks') !== null).toBe(waiting);
  });
});
