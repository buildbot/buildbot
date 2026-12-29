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
import {createRoot, Root} from 'react-dom/client';
import axios from 'axios';
import MockAdapter from 'axios-mock-adapter';
import {DataClient, DataClientContext, RestClient, WebSocketClient} from 'buildbot-data-js';
import {StepBuildCounts} from './StepBuildCounts';

async function flushEffects() {
  await new Promise((resolve) => setTimeout(resolve, 20));
}

describe('StepBuildCounts', () => {
  let container: HTMLDivElement;
  let root: Root;
  let mock: MockAdapter;
  let webSocketClient: WebSocketClient;
  let client: DataClient;

  beforeEach(() => {
    mock = new MockAdapter(axios);
    webSocketClient = new WebSocketClient('url', () => ({}) as WebSocket);
    vi.spyOn(webSocketClient, 'subscribe').mockResolvedValue(undefined);
    vi.spyOn(webSocketClient, 'unsubscribe').mockResolvedValue(undefined);
    client = new DataClient(new RestClient('http://localhost/api/'), webSocketClient);
    container = document.createElement('div');
    root = createRoot(container);
  });

  afterEach(() => {
    root.unmount();
    mock.restore();
    vi.restoreAllMocks();
  });

  function render(ids: string[]) {
    root.render(
      <DataClientContext.Provider value={client}>
        <StepBuildCounts buildrequests={ids.map((id) => ({buildrequestid: id}))} />
      </DataClientContext.Provider>,
    );
  }

  it('counts only the incomplete buildrequests of the step', async () => {
    mock.onGet('http://localhost/api/buildrequests').reply(200, {
      buildrequests: [{buildrequestid: 11, complete: false}],
    });
    render(['11', '12']);

    await vi.waitFor(() => expect(container.textContent).toBe('2 builds, 1 pending build'));
    expect(mock.history.get[0].params).toEqual({buildrequestid__eq: [11, 12], complete: false});

    // events of other steps' buildrequests are ignored
    webSocketClient.eventStream.push({
      k: 'buildrequests/99/new',
      m: {buildrequestid: 99, complete: false},
    });
    await flushEffects();
    expect(container.textContent).toBe('2 builds, 1 pending build');

    webSocketClient.eventStream.push({
      k: 'buildrequests/11/complete',
      m: {buildrequestid: 11, complete: true},
    });
    await vi.waitFor(() => expect(container.textContent).toBe('2 builds, 0 pending builds'));
  });

  it('shows no pending count until the buildrequests are loaded', async () => {
    mock.onGet('http://localhost/api/buildrequests').reply(() => new Promise(() => {}));
    render(['11']);
    await flushEffects();
    await vi.waitFor(() => expect(container.textContent).toBe('1 build'));
  });

  it('keeps the last pending count while a new buildrequest is loading', async () => {
    mock.onGet('http://localhost/api/buildrequests').replyOnce(200, {
      buildrequests: [{buildrequestid: 11, complete: false}],
    });
    render(['11']);
    await vi.waitFor(() => expect(container.textContent).toBe('1 build, 1 pending build'));

    let reply: (response: [number, object]) => void = () => {};
    mock.onGet('http://localhost/api/buildrequests').replyOnce(
      () =>
        new Promise((resolve) => {
          reply = resolve;
        }),
    );
    render(['11', '12']);
    await vi.waitFor(() => expect(mock.history.get.length).toBe(2));
    await flushEffects();
    await vi.waitFor(() => expect(container.textContent).toBe('2 builds, 1 pending build'));

    reply([
      200,
      {
        buildrequests: [
          {buildrequestid: 11, complete: false},
          {buildrequestid: 12, complete: false},
        ],
      },
    ]);
    await vi.waitFor(() => expect(container.textContent).toBe('2 builds, 2 pending builds'));
  });
});
