# This file is part of Buildbot.  Buildbot is free software: you can
# redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE.  See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright Buildbot Team Members

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import Literal
from typing import TypedDict
from typing import final
from typing import overload

from twisted.internet import defer
from twisted.python import log
from typing_extensions import NotRequired

from buildbot.data import resultspec
from buildbot.data.buildrequests import BuildRequestData
from buildbot.data.builds import BuildData
from buildbot.data.logs import LogData
from buildbot.data.steps import StepData
from buildbot.process.properties import Properties
from buildbot.process.properties import renderer
from buildbot.process.results import RETRY
from buildbot.util.twisted import async_to_deferred
from buildbot.util.twisted import gather
from buildbot.warnings import warn_deprecated

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from collections.abc import Mapping
    from collections.abc import Sequence

    from buildbot.data.builders import BuilderData
    from buildbot.data.buildsets import BuildSetData
    from buildbot.data.logchunks import LogChunkData
    from buildbot.data.sourcestamps import PatchData
    from buildbot.db.buildrequests import BuildRequestModel
    from buildbot.master import BuildMaster
    from buildbot.reporters.message import ExtraInfo
    from buildbot.reporters.message import MessageBody
    from buildbot.util.twisted import InlineCallbacksType

# Caps concurrent data queries of one report so a large report doesn't starve the DB pool.
REPORT_DETAIL_FETCH_CONCURRENCY = 10


async def _limited_data_get(
    master: BuildMaster, limiter: defer.DeferredSemaphore, path: tuple[str | int, ...]
) -> Any:
    async with limiter:
        return await master.data.get(path)


class ReportLog(LogData):
    stepname: str
    url: str
    url_raw: str
    url_raw_inline: str
    content: NotRequired[LogChunkData]


class ReportStep(StepData):
    logs: NotRequired[list[ReportLog]]


class ReportBuild(BuildData):
    buildrequest: NotRequired[BuildRequestData]
    buildset: NotRequired[BuildSetData]
    parentbuild: NotRequired[BuildData | None]
    parentbuilder: NotRequired[BuilderData | None]
    builder: NotRequired[BuilderData]
    url: NotRequired[str]
    steps: NotRequired[list[ReportStep]]
    prev_build: NotRequired[BuildData | None]


class PendingBuildRequest(BuildRequestData):
    buildername: str


@final
class PendingBuild(TypedDict):
    properties: dict[str, tuple[Any, str]]
    buildrequest: PendingBuildRequest
    buildset: BuildSetData
    builderid: int
    builder: BuilderData
    url: str
    results: int | None
    complete: bool


class BuildsetDetails(TypedDict):
    buildset: BuildSetData
    builds: list[ReportBuild]


class Report(TypedDict):
    body: MessageBody | bytes
    subject: str | None
    type: str | None
    results: int | None
    builds: list[ReportBuild] | list[PendingBuild] | None
    buildset: BuildSetData | None
    users: list[str]
    patches: list[PatchData] | None
    logs: list[ReportLog] | None
    extra_info: NotRequired[ExtraInfo | None]
    # only set by WorkerMissingGenerator
    worker: NotRequired[str]


@async_to_deferred
async def getPreviousBuild(master: BuildMaster, build: BuildData) -> BuildData | None:
    prev_builds: list[BuildData] = await master.data.get(
        ("builders", build['builderid'], "builds"),
        filters=[
            resultspec.Filter('complete', 'eq', [True]),
            resultspec.Filter('results', 'ne', [RETRY]),
            resultspec.Filter('number', 'lt', [build['number']]),
        ],
        order=['-number'],
        limit=1,
    )
    return prev_builds[0] if prev_builds else None


@defer.inlineCallbacks
def getDetailsForBuildset(
    master: BuildMaster,
    bsid: int,
    want_properties: bool = False,
    want_steps: bool = False,
    want_previous_build: bool = False,
    want_logs: bool = False,
    add_logs: list[str] | bool | None = None,
    want_logs_content: bool | list[str] = False,
) -> InlineCallbacksType[BuildsetDetails]:
    # Here we will do a bunch of data api calls on behalf of the reporters
    # We do try to make *some* calls in parallel with the help of gatherResults, but don't commit
    # to much in that. The idea is to do parallelism while keeping the code readable
    # and maintainable.

    # first, just get the buildset and all build requests for our buildset id
    dl = [
        master.data.get(("buildsets", bsid)),
        master.data.get(
            ('buildrequests',), filters=[resultspec.Filter('buildsetid', 'eq', [bsid])]
        ),
    ]
    (buildset, breqs) = yield defer.gatherResults(dl, consumeErrors=True)
    # next, get the builds of all those build requests
    breqids = [breq['buildrequestid'] for breq in breqs]
    builds: list[ReportBuild] = []
    if breqids:
        builds = list(
            (
                yield master.data.get(
                    ('builds',),
                    filters=[resultspec.Filter('buildrequestid', 'eq', breqids)],
                    order=['buildrequestid', 'buildid'],
                )
            )
        )
    if builds:
        yield getDetailsForBuilds(
            master,
            buildset,
            builds,
            want_properties=want_properties,
            want_steps=want_steps,
            want_previous_build=want_previous_build,
            want_logs=want_logs,
            add_logs=add_logs,
            want_logs_content=want_logs_content,
        )

    return {"buildset": buildset, "builds": builds}


@defer.inlineCallbacks
def getDetailsForBuild(
    master: BuildMaster,
    build: ReportBuild,
    want_properties: bool = False,
    want_steps: bool = False,
    want_previous_build: bool = False,
    want_logs: bool = False,
    add_logs: list[str] | bool | None = None,
    want_logs_content: bool | list[str] = False,
) -> InlineCallbacksType[None]:
    buildrequest = yield master.data.get(("buildrequests", build['buildrequestid']))
    buildset = yield master.data.get(("buildsets", buildrequest['buildsetid']))
    build['buildrequest'] = buildrequest
    build['buildset'] = buildset

    parentbuild = None
    parentbuilder = None
    if buildset['parent_buildid']:
        parentbuild = yield master.data.get(("builds", buildset['parent_buildid']))
        parentbuilder = yield master.data.get(("builders", parentbuild['builderid']))
    build['parentbuild'] = parentbuild
    build['parentbuilder'] = parentbuilder

    yield getDetailsForBuilds(
        master,
        buildset,
        [build],
        want_properties=want_properties,
        want_steps=want_steps,
        want_previous_build=want_previous_build,
        want_logs=want_logs,
        add_logs=add_logs,
        want_logs_content=want_logs_content,
    )


@async_to_deferred
async def get_details_for_buildrequest(
    master: BuildMaster, buildrequest: BuildRequestModel, build: dict[str, Any]
) -> None:
    warn_deprecated(
        '4.5.0',
        'get_details_for_buildrequest() has been deprecated, use get_pending_build() instead',
    )
    pending_build = await get_pending_build(master, buildrequest, build.get('properties', {}))
    build.update({k: v for k, v in pending_build.items() if k != 'properties'})


async def get_pending_build(
    master: BuildMaster,
    buildrequest: BuildRequestModel,
    properties: dict[str, tuple[Any, str]],
) -> PendingBuild:
    buildset = await master.data.get(("buildsets", buildrequest.buildsetid))
    builder = await master.data.get(("builders", buildrequest.builderid))

    return {
        'properties': properties,
        'buildrequest': {
            'buildrequestid': buildrequest.buildrequestid,
            'buildsetid': buildrequest.buildsetid,
            'builderid': buildrequest.builderid,
            'buildername': buildrequest.buildername,
            'submitted_at': buildrequest.submitted_at,
            'complete_at': buildrequest.complete_at,
            'complete': buildrequest.complete,
            'results': buildrequest.results,
            'waited_for': buildrequest.waited_for,
            'priority': buildrequest.priority,
            'claimed': buildrequest.claimed,
            'claimed_at': buildrequest.claimed_at,
            'claimed_by_masterid': buildrequest.claimed_by_masterid,
            'properties': None,
        },
        'buildset': buildset,
        'builderid': buildrequest.builderid,
        'builder': builder,
        'url': getURLForBuildrequest(master, buildrequest.buildrequestid),
        'results': None,
        'complete': False,
    }


def should_attach_log(logs_config: list[str] | bool, log: ReportLog) -> bool:
    if isinstance(logs_config, bool):
        return logs_config

    if log['name'] in logs_config:
        return True

    long_name = f"{log['stepname']}.{log['name']}"
    if long_name in logs_config:
        return True

    return False


@async_to_deferred
async def getDetailsForBuilds(
    master: BuildMaster,
    buildset: BuildSetData,
    builds: list[ReportBuild],
    want_properties: bool = False,
    want_steps: bool = False,
    want_previous_build: bool = False,
    want_logs: bool = False,
    add_logs: list[str] | bool | None = None,
    want_logs_content: bool | list[str] = False,
) -> None:
    if not builds:
        return

    limiter = defer.DeferredSemaphore(REPORT_DETAIL_FETCH_CONCURRENCY)
    builderids = sorted({build['builderid'] for build in builds if 'builder' not in build})
    builders = (
        await master.data.get(
            ('builders',), filters=[resultspec.Filter('builderid', 'eq', builderids)]
        )
        if builderids
        else []
    )
    buildersbyid = {builder['builderid']: builder for builder in builders}

    want_logs_content = _resolve_want_log_content(add_logs, want_logs_content)

    if want_logs_content is not False:
        want_logs = True
    if want_logs:
        want_steps = True

    fetches: list[Coroutine[Any, Any, None]] = []
    for build in builds:
        if 'builder' not in build:
            build['builder'] = buildersbyid[build['builderid']]
        build['buildset'] = buildset
        build['url'] = getURLForBuild(master, build['builderid'], build['number'])

        if want_properties:
            fetches.append(populate_report_build_properties(build, master, limiter))

        if want_previous_build:
            fetches.append(populate_report_build_prev_build(build, master, limiter))

        if want_steps:
            fetches.append(
                populate_report_build_steps(
                    build,
                    master,
                    limiter,
                    want_logs=want_logs,
                    want_logs_content=want_logs_content,
                )
            )

    await gather(fetches)


# perhaps we need data api for users with sourcestamps/:id/users
@defer.inlineCallbacks
def getResponsibleUsersForSourceStamp(
    master: BuildMaster, sourcestampid: int
) -> InlineCallbacksType[list[str]]:
    changesd = master.data.get(("sourcestamps", sourcestampid, "changes"))
    sourcestampd = master.data.get(("sourcestamps", sourcestampid))
    changes, sourcestamp = yield defer.gatherResults([changesd, sourcestampd], consumeErrors=True)
    blamelist: set[str] = set()
    # normally, we get only one, but just assume there might be several
    for c in changes:
        blamelist.add(c['author'])
    # Add patch author to blamelist
    if 'patch' in sourcestamp and sourcestamp['patch'] is not None:
        blamelist.add(sourcestamp['patch']['author'])
    blamelist_sorted = list(blamelist)
    blamelist_sorted.sort()
    return blamelist_sorted


# perhaps we need data api for users with builds/:id/users
@defer.inlineCallbacks
def getResponsibleUsersForBuild(
    master: BuildMaster, buildid: int
) -> InlineCallbacksType[list[str]]:
    dl = [
        master.data.get(("builds", buildid, "changes")),
        master.data.get(("builds", buildid, 'properties')),
    ]
    changes, properties = yield defer.gatherResults(dl, consumeErrors=True)
    blamelist: set[str] = set()

    # add users from changes
    for c in changes:
        blamelist.add(c['author'])

    # add owner from properties
    if 'owner' in properties:
        owner = properties['owner'][0]
        if isinstance(owner, str):
            blamelist.add(owner)
        else:
            blamelist.update(owner)
            log.msg(f"Warning: owner property is a list for buildid {buildid}. ")
            log.msg(f"Please report a bug: changes: {changes}. properties: {properties}")

    # add owner from properties
    if 'owners' in properties:
        blamelist.update(properties['owners'][0])

    blamelist_sorted = list(blamelist)
    blamelist_sorted.sort()
    return blamelist_sorted


# perhaps we need data api for users with buildsets/:id/users
@defer.inlineCallbacks
def get_responsible_users_for_buildset(
    master: BuildMaster, buildsetid: int
) -> InlineCallbacksType[list[str]]:
    props = yield master.data.get(("buildsets", buildsetid, "properties"))

    # TODO: This currently does not track what changes were in the buildset. getChangesForBuild()
    # would walk the change graph until it finds last successful build and uses the authors of
    # the changes as blame list. Probably this needs to be done here too
    owner = props.get("owner", None)
    if owner:
        return [owner[0]]
    return []


def getURLForBuild(master: BuildMaster, builderid: int, build_number: int) -> str:
    prefix = master.config.buildbotURL
    return prefix + f"#/builders/{builderid}/builds/{build_number}"


def getURLForBuildrequest(master: BuildMaster, buildrequestid: int) -> str:
    prefix = master.config.buildbotURL
    return f"{prefix}#/buildrequests/{buildrequestid}"


def get_url_for_log(
    master: BuildMaster, builderid: int, build_number: int, step_number: int, log_slug: str
) -> str:
    prefix = master.config.buildbotURL
    return (
        f"{prefix}#/builders/{builderid}/builds/{build_number}/"
        + f"steps/{step_number}/logs/{log_slug}"
    )


def get_url_for_log_raw(master: BuildMaster, logid: int, suffix: str) -> str:
    prefix = master.config.buildbotURL
    return f"{prefix}api/v2/logs/{logid}/{suffix}"


@renderer
def URLForBuild(props: Properties) -> str:
    build = props.getBuild()
    return build.getUrl()


@overload
def merge_reports_prop(reports: list[Report], prop: Literal['body']) -> MessageBody | bytes: ...


@overload
def merge_reports_prop(reports: list[Report], prop: Literal['results']) -> int | None: ...


@overload
def merge_reports_prop(
    reports: list[Report], prop: Literal['builds']
) -> list[ReportBuild] | list[PendingBuild] | None: ...


@overload
def merge_reports_prop(reports: list[Report], prop: Literal['users']) -> list[str] | None: ...


@overload
def merge_reports_prop(
    reports: list[Report], prop: Literal['patches']
) -> list[PatchData] | None: ...


@overload
def merge_reports_prop(reports: list[Report], prop: Literal['logs']) -> list[ReportLog] | None: ...


def merge_reports_prop(reports: Sequence[Mapping[str, Any]], prop: str) -> Any:
    result = None
    for report in reports:
        if prop in report and report[prop] is not None:
            if result is None:
                result = report[prop]
            else:
                result += report[prop]

    return result


def merge_reports_prop_take_first(
    reports: list[Report], prop: Literal['subject', 'type', 'worker']
) -> str | None:
    for report in reports:
        if prop in report and report[prop] is not None:
            return report[prop]

    return None


def _resolve_want_log_content(
    add_logs: bool | list[str] | None, formatter_want_logs_content: bool | list[str]
) -> bool | list[str]:
    if add_logs is None or add_logs is False:
        return formatter_want_logs_content
    if add_logs is True or formatter_want_logs_content is True:
        return True
    if formatter_want_logs_content is False:
        return list(add_logs)
    return [*add_logs, *formatter_want_logs_content]


async def populate_report_build_builder(
    build: ReportBuild, master: BuildMaster, limiter: defer.DeferredSemaphore
) -> None:
    if 'builder' not in build:
        build['builder'] = await _limited_data_get(
            master, limiter, ("builders", build['builderid'])
        )


async def populate_report_log_content(
    log: ReportLog,
    master: BuildMaster,
    limiter: defer.DeferredSemaphore,
) -> None:
    if 'content' not in log:
        log_content: LogChunkData | None = await _limited_data_get(
            master, limiter, ("logs", log['logid'], 'contents')
        )
        if log_content is not None:
            log['content'] = log_content


async def populate_report_build_properties(
    build: ReportBuild,
    master: BuildMaster,
    limiter: defer.DeferredSemaphore,
) -> None:
    # data API builds default to empty properties, so a build without any is fetched again
    if not build.get('properties'):
        build['properties'] = await _limited_data_get(
            master, limiter, ("builds", build['buildid'], 'properties')
        )


async def populate_report_build_prev_build(
    build: ReportBuild, master: BuildMaster, limiter: defer.DeferredSemaphore
) -> None:
    if 'prev_build' not in build:
        async with limiter:
            build['prev_build'] = await getPreviousBuild(master, build)


async def populate_report_build_steps(
    build: ReportBuild,
    master: BuildMaster,
    limiter: defer.DeferredSemaphore,
    want_logs: bool,
    want_logs_content: bool | list[str],
) -> None:
    if 'steps' not in build:
        steps: list[StepData] | None = await _limited_data_get(
            master, limiter, ("builds", build['buildid'], 'steps')
        )
        if steps is None:
            steps = []
        build['steps'] = [ReportStep(**step) for step in steps]

    if want_logs:
        await gather(
            populate_report_step_logs(
                step,
                master,
                limiter,
                builderid=build['builderid'],
                build_number=build['number'],
                want_logs_content=want_logs_content,
            )
            for step in build['steps']
        )


async def populate_report_step_logs(
    step: ReportStep,
    master: BuildMaster,
    limiter: defer.DeferredSemaphore,
    builderid: int,
    build_number: int,
    want_logs_content: bool | list[str],
) -> None:
    if 'logs' not in step:
        logs: list[LogData] = await _limited_data_get(
            master, limiter, ("steps", step['stepid'], 'logs')
        )
        step['logs'] = [
            ReportLog(
                **log_data,
                stepname=step['name'],
                url=get_url_for_log(
                    master,
                    builderid,
                    build_number,
                    step['number'],
                    log_data['slug'],
                ),
                url_raw=get_url_for_log_raw(master, log_data['logid'], 'raw'),
                url_raw_inline=get_url_for_log_raw(master, log_data['logid'], 'raw_inline'),
            )
            for log_data in logs
        ]

    await gather(
        populate_report_log_content(report_log, master, limiter)
        for report_log in step['logs']
        if should_attach_log(want_logs_content, report_log)
    )
