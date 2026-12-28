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

import {observer} from 'mobx-react';
import {Buildrequest, useDataAccessor, useDataApiDynamicQueryResolved} from 'buildbot-data-js';
import {BuildRequestInfoByUrls} from '../../util/StepUrls';

const renderAmount = (count: number, what: string) => {
  return `${count} ${what}${count === 1 ? '' : 's'}`;
};

type StepBuildCountsProps = {
  buildrequests: BuildRequestInfoByUrls[];
};

export const StepBuildCounts = observer(({buildrequests}: StepBuildCountsProps) => {
  const accessor = useDataAccessor([]);
  const ids = buildrequests.map((br) => Number(br.buildrequestid));

  const pendingQuery = useDataApiDynamicQueryResolved(ids, () =>
    Buildrequest.getAll(accessor, {query: {buildrequestid__eq: ids, complete: false}}),
  );

  return (
    <>
      {renderAmount(ids.length, 'build')}
      {pendingQuery.isResolved() && `, ${renderAmount(pendingQuery.array.length, 'pending build')}`}
    </>
  );
});
