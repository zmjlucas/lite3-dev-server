# Security and operating limits

## Report a problem privately

Use [GitHub private vulnerability reporting](https://github.com/zmjlucas/lite3-studio/security/advisories/new). Include the affected release or commit, platform, impact and a minimal reproduction. Keep sensitive reports out of public issues. Remove private hostnames, user names, keys, device serial numbers, camera images and local paths. Keep raw hardware logs private. Coordinate a fix with the maintainer before disclosure. Release fixes through a protected PR to `main` and carry them back to `dev`.

## Network access

Lite3 Service assumes a trusted private network. Its HTTP listener accepts requests without a login. Any client that can reach it can read feedback and camera images and request control or a stop. Keep the service off public networks. The default perception host is `192.168.1.103`. For an SSH-only installation, bind the service to loopback and use a tunnel. Verify SSH fingerprints for every hop. The [setup guide](docs/development/service.md) lists the factory connection settings. Keep private credentials out of profiles, exports and reports.

Install software from the project's GitHub Releases. Verify the file against `SHA256SUMS` and check the release notes for signing and platform coverage. A checksum detects a changed file. Use a trusted source for the checksum list too. Review any branch or local service ZIP before deployment. A deployment installs executable code on the perception host.

## Robot access

A hardware installation can send commands to the motion controller at `192.168.1.120:43893`. One expiring lease covers the dog and arm. Input sequence numbers and deadlines limit the effect of stale commands. An observer can request an emergency stop. Reset requires the observed safety revision. Software stop requests cannot guarantee physical stopping. Maintain an independent physical stop procedure.

The R5 worker can open the serial port for feedback, which can reset the controller. Each arm movement sends all five joint targets. An omitted joint can move when feedback differs from its commanded angle. Check clearance for the whole arm and review [R5 feedback and operating limits](docs/development/arm.md). Use a human observer to confirm the physical outcome.
