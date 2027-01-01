"""Config files for the tests of settings koi no longer has."""

import yaml


class _Dumper(yaml.SafeDumper):
    """Lists indented below their key, as people write them: koi's yaml editor refuses the other form."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def dump(data) -> str:
    return yaml.dump(data, Dumper=_Dumper, default_flow_style=None)
