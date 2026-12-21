# School start and end

Each student gets two schedule sensors: **School Start** and **School End**.
They show local times as `HH:MM` using the existing schedule data, without
additional API requests.

Before 17:00, they use today's active lessons. At or after 17:00, or when today
has no active lessons, they use the coordinator's next-school-day list.
Free hours and cancelled lessons are excluded. The earliest start and latest
end of the selected date determine the boundaries.

The selection is evaluated when Home Assistant updates the entity state. The
17:00 rollover therefore becomes visible on the next coordinator update, not
necessarily at exactly 17:00. No separate minute timer is added.

Attributes include `school_date`, `schedule_source` (`today_lessons` or
`next_school_day`) and `lesson_count`. No available active lessons produces
`No lessons`. Missing or invalid times produce an unknown affected boundary;
unavailable student data remains unknown/unavailable through the existing
coordinator entity behavior.

These sensors use times already normalized by the coordinator. Accurate times
on the first refresh require the current-class-hours fix in PR #14. The next
school day is limited to the data selected by the existing coordinator; this
change does not extend its lookahead or search past an entirely cancelled next
school day.

Existing manually configured template sensors remain separate and unchanged.
The new sensors do not migrate dashboard entity references automatically.
