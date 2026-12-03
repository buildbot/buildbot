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
import {Card} from 'react-bootstrap';
import {FaInfoCircle} from 'react-icons/fa';
import {buildbotSetupPlugin} from 'buildbot-plugin-support';
import {
  DataClientContext,
  EndpointDescription,
  EndpointFieldSpec,
  useApplicationSpec,
} from 'buildbot-data-js';
import {ConfigContext} from 'buildbot-ui';
import {useContext, useState} from 'react';
import {RawData} from '../../components/RawData/RawData';

type EndpointListItemProps = {
  spec: EndpointDescription;
};

const EndpointListItem = ({spec}: EndpointListItemProps) => {
  const [showDetail, setShowDetail] = useState<boolean>(false);

  const renderDetailedDescription = () => {
    if (spec.type_spec.fields === undefined) {
      return <></>;
    }
    const fields: EndpointFieldSpec[] = spec.type_spec.fields;
    fields.sort((a, b) => a.name.localeCompare(b.name));

    return (
      <dl className="dl-horizontal">
        {fields.map((field) => {
          return (
            <span>
              <dt>{field.name}</dt>
              <dd>
                {field.type}
                {field.type === 'list' ? <span>{JSON.stringify(field.type_spec)}</span> : <></>}
              </dd>
            </span>
          );
        })}
      </dl>
    );
  };

  const fieldCount = spec.type_spec.fields !== undefined ? spec.type_spec.fields.length : 0;

  return (
    <li key={spec.path} className="list-group-item">
      <b
        onClick={(_e) => {
          setShowDetail(!showDetail);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            setShowDetail(!showDetail);
          }
        }}
        role="button"
        tabIndex={0}
      >
        /{spec.path}:
      </b>
      {fieldCount} fields
      {showDetail ? renderDetailedDescription() : <></>}
    </li>
  );
};

export const AboutView = observer(() => {
  const config = useContext(ConfigContext);

  const dataClient = useContext(DataClientContext);
  const applicationSpecs = useApplicationSpec(dataClient);

  return (
    <div className="container bb-about-view">
      <Card bg="light" className="mb-3">
        <Card.Body>
          <h2>
            <img src="icon.svg" alt="" width="64px" className="nut-spin" />
            &nbsp;About this&nbsp;
            <a href="https://buildbot.net">buildbot</a>&nbsp;running for&nbsp;
            <a href={config.titleURL}>{config.title}</a>
          </h2>
          <div className="col-sm-12">
            <ul>
              {config.versions.map((version) => (
                <li key={version[0]}>
                  {version[0]} version: {version[1]}
                </li>
              ))}
            </ul>
          </div>
        </Card.Body>
      </Card>
      <Card bg="light" className="mb-3">
        <Card.Body>
          <h2>Configuration</h2>buildbot-www is configured using
          <RawData data={config}></RawData>
        </Card.Body>
      </Card>
      <Card bg="light" className="mb-3">
        <Card.Body>
          <h2>API description</h2>
          <ul className="list-group">
            {applicationSpecs
              .sort((a, b) => a.path.localeCompare(b.path))
              .map((spec) => (
                <EndpointListItem spec={spec} />
              ))}
          </ul>
        </Card.Body>
      </Card>
    </div>
  );
});

buildbotSetupPlugin((reg) => {
  reg.registerMenuGroup({
    name: 'about',
    caption: 'About',
    icon: <FaInfoCircle />,
    order: 99,
    route: '/about',
    parentName: null,
  });

  reg.registerRoute({
    route: '/about',
    group: null,
    element: () => <AboutView />,
  });
});
