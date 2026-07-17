# VPN benchmark scripts and data

These scripts are used to run a set of benchmarks for IPsec, Wireguard and OpenVPN.
The original experiment was for my Master's thesis.

## Interesting findings

### Setup quickly

- 4 machines
- Traffic goes client1 -> router1 --(tunnel)-> router2 -> client2

### Generic Receive Offload

I was a bit surprised to find that disabling GRO greatly affects IPsec performance.
I found this out by chance when investigating inconsistent PCAP sizes.

| Protocol | GRO enabled | GRO disabled |
| --------------- | --------------- | --------------- |
| Control | 9.21 Gbit/s | 9.21 Gbit/s |
| IPsec | 5.62 Gbit/s | 2.90 Gbit/s |
| IPsec (esp6_offload) | 7.11 Gbit/s | 2.77 Gbit/s |

- Big difference (didn't affect control/WG/ovpn)
- GRO off offload is harmful (worse than without offload)

### Two way runs

| Protocol | 1 way | 2 way (average) |
| --------------- | --------------- | --------------- |
| Control | 9.25 Gbit/s | 9.01 Gbit/s |
| IPsec | 5.20 Gbit/s | 2.69 Gbit/s |
| IPsec (esp6_offload) run 1 | 6.79 Gbit/s | 3.22 Gbit/s |
| IPsec (esp6_offload) run 2 | 7.10 Gbit/s | 6.11 Gbit/s |

- Most of the time the 2-way average is about half of 1-way result
- Sometimes the tunnels end up on different cores, and the speed almost doubles

- RSS hashes the flow to different CPU cores, might be the reason for the 2-way stuff
- Test routing based stuff with IPsec
- Test per-CPU-SA:s
- FreeBSD tests?
- Flame graph for visualization
