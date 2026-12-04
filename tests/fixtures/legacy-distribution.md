# Previous SDK distribution fixture

`lite3_dev_server-0.7.0-py3-none-any.whl` was built from the pre-refactor
commit `fe29c7ee865f592799f98508972b8fca9aae4224` with `python -m build
--wheel --no-isolation`. The source came from a Git archive, so its embedded
build information has an unknown source revision.

SHA-256: `42d2c81c70f36697ac83aa44c66a526c0b00a087a237b3bd3fc05f3513569f07`

The distribution check installs this wheel before the current release. It
checks the upgrade, the new SDK import, and removal of both old packages.
