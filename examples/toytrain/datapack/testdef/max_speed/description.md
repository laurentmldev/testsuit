# {{ testdef.name }}

The pilot accelerates with its nominal profile: {{ train.pilot_profile.start_speed_mps }} m/s for
{{ train.pilot_profile.start_hold_s }} s, then {{ train.pilot_profile.step_mps }} m/s more every
{{ train.pilot_profile.step_period_s }} s. The propulsion could reach {{ train.physical_max_mps }} m/s:
the test checks that the speed **never exceeds {{ train.speed_limit_mps }} m/s**, the limit of the pilot software.

![Expected speed profile](docs/speed_profile.svg "Expected speed profile")

## Procedure

1. Bring the bench up: deploy every input, start the simulations, the telemetry and the acquisition, the pilot last.
2. Let the train run for {{ scenario.duration_s }} s, with no obstacle on the track.
3. Stop everything, collect the outputs, then check them against the criteria of the exploit phase.

## Scenario

@include{scenario.yml}
