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
from typing import ClassVar

from twisted.internet import defer
from zope.interface import implementer

from buildbot import interfaces
from buildbot.reporters import utils
from buildbot.reporters.message import MessageFormatter
from buildbot.reporters.message import MessageFormatterBase
from buildbot.reporters.message import MessageFormatterRenderable

from .utils import BuildStatusGeneratorMixin

if TYPE_CHECKING:
    from collections.abc import Sequence

    from buildbot.master import BuildMaster
    from buildbot.reporters.base import ReporterBase
    from buildbot.reporters.utils import Report
    from buildbot.reporters.utils import ReportBuild
    from buildbot.util.twisted import InlineCallbacksType


@implementer(interfaces.IReportGenerator)
class BuildStatusGenerator(BuildStatusGeneratorMixin):
    wanted_event_keys = [
        ('builds', None, 'finished'),
    ]

    compare_attrs: ClassVar[Sequence[str]] = ['formatter']

    def __init__(
        self,
        mode: str | tuple[str, ...] = ("failing", "passing", "warnings"),
        tags: list[str] | None = None,
        builders: list[str] | None = None,
        schedulers: list[str] | None = None,
        branches: list[str] | None = None,
        add_logs: list[str] | bool | None = None,
        add_patch: bool = False,
        report_new: bool = False,
        message_formatter: MessageFormatter | None = None,
    ) -> None:
        subject = "Buildbot %(result)s in %(title)s on %(builder)s"
        super().__init__(mode, tags, builders, schedulers, branches, subject, add_logs, add_patch)
        if message_formatter is not None:
            self.formatter = message_formatter
        else:
            self.formatter = MessageFormatter()

        if report_new:
            self.wanted_event_keys = [
                ('builds', None, 'finished'),
                ('builds', None, 'new'),
            ]

    @defer.inlineCallbacks
    def generate(
        self,
        master: BuildMaster,
        reporter: ReporterBase,
        key: tuple[str, ...],
        build: ReportBuild,
    ) -> InlineCallbacksType[Report | None]:
        _, _, event = key
        is_new = event == 'new'

        yield self._fetch_details_for_props_filter(master, build)
        if not self.is_message_needed_by_props(build):
            return None
        if not is_new:
            if self._want_previous_build():
                limiter = defer.DeferredSemaphore(utils.REPORT_DETAIL_FETCH_CONCURRENCY)
                yield utils.populate_report_build_prev_build(build, master, limiter)
            if not self.is_message_needed_by_results(build):
                return None

        yield utils.getDetailsForBuild(
            master,
            build,
            want_properties=self.formatter.want_properties,
            want_steps=self.formatter.want_steps,
            want_logs=self.formatter.want_logs,
            add_logs=self.add_logs,
            want_logs_content=self.formatter.want_logs_content,
        )

        report = yield self.build_message(self.formatter, master, reporter, build)
        return report


@implementer(interfaces.IReportGenerator)
class BuildStartEndStatusGenerator(BuildStatusGeneratorMixin):
    wanted_event_keys = [
        ('builds', None, 'new'),
        ('builds', None, 'finished'),
    ]

    compare_attrs: ClassVar[Sequence[str]] = ['start_formatter', 'end_formatter']

    def __init__(
        self,
        tags: list[str] | None = None,
        builders: list[str] | None = None,
        schedulers: list[str] | None = None,
        branches: list[str] | None = None,
        add_logs: list[str] | bool | None = None,
        add_patch: bool = False,
        start_formatter: MessageFormatterBase | None = None,
        end_formatter: MessageFormatterBase | None = None,
    ) -> None:
        super().__init__('all', tags, builders, schedulers, branches, None, add_logs, add_patch)
        if start_formatter is not None:
            self.start_formatter = start_formatter
        else:
            self.start_formatter = MessageFormatterRenderable('Build started.')
        if end_formatter is not None:
            self.end_formatter = end_formatter
        else:
            self.end_formatter = MessageFormatterRenderable('Build done.')

    @defer.inlineCallbacks
    def generate(
        self,
        master: BuildMaster,
        reporter: ReporterBase,
        key: tuple[str, ...],
        build: ReportBuild,
    ) -> InlineCallbacksType[Report | None]:
        _, _, event = key
        is_new = event == 'new'

        formatter = self.start_formatter if is_new else self.end_formatter

        yield self._fetch_details_for_props_filter(master, build)
        if not self.is_message_needed_by_props(build):
            return None

        yield utils.getDetailsForBuild(
            master,
            build,
            want_properties=formatter.want_properties,
            want_steps=formatter.want_steps,
            want_logs=formatter.want_logs,
            add_logs=self.add_logs,
            want_logs_content=formatter.want_logs_content,
        )

        report = yield self.build_message(formatter, master, reporter, build)
        return report
