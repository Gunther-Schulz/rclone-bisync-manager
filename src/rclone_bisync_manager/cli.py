import argparse


def parse_args():
    parser = argparse.ArgumentParser(description="RClone BiSync Manager")
    parser.add_argument('--version', '-V', action='store_true',
                        help='Show version and exit.')

    # Global options
    global_parser = argparse.ArgumentParser(add_help=False)
    global_parser.add_argument('--console-log', action='store_true',
                               help='Print log messages to the console in addition to the log files. Only with daemon start; '
                                    'sync always prints what it does.')
    global_parser.add_argument('-d', '--dry-run', action='store_true',
                               help='Perform a dry run: no file is changed; a missing local folder is created. Only with sync and daemon start.')
    global_parser.add_argument('--config', type=str,
                               help='Specify a custom config file location. A daemon that is running keeps its own: a command '
                                    'for it is refused where the two differ.')

    subparsers = parser.add_subparsers(dest='command', required=False)

    # Daemon command
    daemon_parser = subparsers.add_parser(
        'daemon', parents=[global_parser], help='Run in daemon mode')
    daemon_parser.add_argument('action', choices=['start', 'stop', 'status', 'reload', 'pause', 'resume'],
                               help='Action to perform on the daemon. pause: no job starts by itself until resume')
    daemon_parser.add_argument('--hours', type=float,
                               help='With pause: go on by itself after so many hours')

    # Sync command
    sync_parser = subparsers.add_parser(
        'sync', parents=[global_parser], help='Perform a sync operation')
    sync_parser.add_argument('sync_jobs', nargs='*',
                             help='Specify sync jobs to run (optional, run all active jobs if not specified)')
    sync_parser.add_argument('--resync', nargs='*', metavar='JOB_KEY',
                             help='Force a resynchronization of the named job(s), ignoring previous sync status. '
                                  'Without a name here: of the jobs named after sync.')
    sync_parser.add_argument('--force-bisync', action='store_true',
                             help='Pass --force to rclone, DISABLING the --max-delete safety '
                                  'check so an unlimited number of files may be deleted. This '
                                  'does not recover a job that needs a resync -- use --resync '
                                  'for that. Applies to the jobs named after sync, and is refused without one.')

    # Add sync job command
    add_sync_parser = subparsers.add_parser('add-sync', parents=[global_parser],
                                            help='Add a sync job for immediate execution')
    add_sync_parser.add_argument(
        'sync_jobs', nargs='+', help='Names of the sync jobs to add')

    args = parser.parse_args()

    if getattr(args, 'version', False):
        return args
    if args.command is None:
        parser.error('the following arguments are required: command')
    problem = without_effect(args)
    if problem:
        parser.error(problem)
    return args


def without_effect(args):
    """An option that this command would drop is refused: `add-sync JOB -d` once synced for real, deletions included."""
    does = f"{args.command} {args.action}" if args.command == "daemon" else args.command
    if args.dry_run and does not in ("sync", "daemon start"):
        return (f"-d/--dry-run does not work with {does}"
                + (", which hands the job to the running daemon, and that syncs for real. Nothing was started. For a dry run: "
                   f"`daemon stop`, then `sync {' '.join(args.sync_jobs)} -d`" if does == "add-sync" else ". Nothing was done"))
    if args.console_log and does not in ("sync", "daemon start"):
        return f"--console-log does not work with {does}, only with daemon start. Nothing was done"
    if does == "sync" and args.force_bisync and not args.sync_jobs:
        return ("--force-bisync lifts the limit for deletions, so it needs the names of the jobs right after sync: `sync JOB --force-bisync`. "
                "Nothing was synced")
    if does == "sync" and args.resync == [] and not args.sync_jobs:
        return "--resync needs the names of the jobs: `sync JOB --resync`. Nothing was synced"
    if getattr(args, "hours", None) is not None and does != "daemon pause":
        return f"--hours does not work with {does}, only with daemon pause. Nothing was done"
    return None
