# Home Assistant releases

When pushing an integration update, include a HACS release unless the user opts out.

1. Check existing GitHub tags and releases. Bump `version` in `custom_components/fan_speed_control/manifest.json` using semantic versioning.
2. Run the tests, commit the version bump with the update, and push to `master`.
3. Publish a GitHub release with a matching `vX.Y.Z` tag on the pushed commit. Never move an existing tag.
4. Verify the remote tag points to that commit and the release is public and stable.
