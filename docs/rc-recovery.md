# Recover a stopped RC promotion

The scheduled promotion copies the GHCR release candidate to Docker Hub
first and GHCR last. The two writes are independent. A failed job can
leave either tag updated even when its verification step failed.

1. Pause operator retries. Record the intended digest from the failed
   run and check for a newer release, build or concurrent publisher.
   Coordinate exclusive access with all publishers through final
   readback. Stop if that cannot be guaranteed. The promotion concurrency
   group does not cover every writer.
2. Read the current digests using authorized registry access. Substitute
   the actual mirror account for DOCKER_USERNAME. Stop on any ambiguous
   result, denied access or network error.

   ```sh
   regctl image digest ghcr.io/ryakel/stream-harvestarr:rc
   regctl image digest "docker.io/${DOCKER_USERNAME:?}/stream-harvestarr:latest"
   regctl image digest ghcr.io/ryakel/stream-harvestarr:latest
   ```

3. If the RC has moved or a newer publisher intervened, stop. A fresh
   run resolves the RC again and could publish a different release.
   Otherwise, compare both latest tags with the intended digest and last
   known good release. If both already match the intended digest, verify the
   remaining job steps separately. While the RC still matches, the duplicate guard
   refuses another promotion.
4. If only Docker Hub advanced or neither tag advanced, confirm GHCR
   still has the previous release and the failed operation is safe to
   repeat. Resolve the original failure first. With release
   authorization, start a fresh guarded promotion from the reviewed
   workflow. It resolves the current RC again. Never restart at the
   copy step or bypass the guard. Recheck both latest digests afterwards.
5. If the RC moved, only GHCR advanced, either tag is unexpectedly absent,
   or the digests cannot be explained, leave the tags alone and escalate
   to the release owner. A stale RC can differ from latest too.

Run `python -m pytest test/test_promotion_guard.py -q` on Linux for the
offline guard cases. They do not verify registry permissions or copy images.
