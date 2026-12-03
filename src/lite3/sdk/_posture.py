"""Read-only counterpart of the standalone server's posture admission check."""
from typing import Optional

from lite3.protocol.wire import DogFeedback


def posture_source(feedback: DogFeedback, destination: Optional[str] = None) -> Optional[str]:
    """Return the observed origin permitted for this request, or no permission.

    Startup 98 has no known physical posture. Only verified legacy decoding can
    supply its initialization marker, and only a standing request may use it.
    """
    if not feedback['fresh'] or not feedback['observed'] or feedback['simulated']:
        return None
    posture = feedback.get('posture', 'unknown')
    if posture in ('lying', 'standing'):
        return posture
    if (destination == 'standing' and feedback['observed'] and not feedback['simulated']
            and feedback.get('initialization') == 'awaiting_first_stand'
            and feedback['basic_state'] == 98 and feedback['gait_state'] == 0
            and feedback['motion_state'] == 0 and feedback.get('balanced') is True):
        return 'awaiting_first_stand'
    return None
