"""The arguments of a condor job's executable, made safe to write to its log.

The app's job executables (scenario and realization upload, status update) are sent to the condor worker one file
each, so code they share lives here.
"""
import re

# The password of a url (the database url: ``postgresql://user:password@host``), up to the url's last ``@``
URL_PASSWORD = re.compile(r'(://[^/:@]*:)[^/]*@')


def loggable_args(args, password_position=None):
    """The job's arguments as they can go in its log: the password at ``password_position`` and the one in any url
    (the database url: ``postgresql://user:password@host``, up to its last ``@``) replaced by ``***``."""
    return [
        '***' if position == password_position else URL_PASSWORD.sub(r'\1***@', str(arg))
        for position, arg in enumerate(args)
    ]
