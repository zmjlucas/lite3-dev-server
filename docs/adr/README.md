# Architecture decisions

Accepted 17 December 2026. The [glossary](../../CONTEXT.md) defines the operating terms.

## 001. One device API

The Studio worker and CLI use the public async SDK. An observing client can read feedback without holding control. Only a control session can submit motion. One lease covers both devices, so conflicting dog and arm commands cannot proceed independently. Emergency stop remains available to an observer. Local sequence construction and validation have no connection side effects.

## 002. Release together and negotiate by capability

One root `VERSION` identifies Studio, the SDK and the service. Changes to any component produce a complete release. Increment the control or camera revision only for incompatible wire changes in that family. A camera mismatch can leave control available. A product version difference alone permits compatible calls. Maintenance checks the selected service manifest separately so a rollback can verify the process it actually started.

## 003. Keep the robot runtime independent

Python 3.13 builds the desktop worker. The SDK serves Python 3.11–3.15. A robot can continue to use Python 3.8 and a separate R5 worker can run on 3.6. Copy the shared protocol from one source into the SDK and service. Build the service archive from its own pins and distribute the same bytes with each client. A robot operator decides when to activate it.

## 004. Preserve release evidence

Use [the release procedure](../development/releases.md) to record platform timings, hardware outcomes and installer checks. CI counts overlapping check intervals once per target. A hardware waiver must identify the candidate and the person who approved it.

The [Windows 11 report for v1.0.0](https://github.com/zmjlucas/lite3-studio/pull/58#issuecomment-7809256941) applies only to the installer identified by its SHA-256 digest. Later releases use GitHub-hosted runners for installer checks.
