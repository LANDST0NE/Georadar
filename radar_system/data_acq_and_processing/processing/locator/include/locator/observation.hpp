#pragma once

namespace radar::locator {

// One outbound locator observation: object position relative to the radar in metres.
// `crs` is the cross-range (X) coordinate; `dst` is the range (Z) coordinate.
// Values use double so that, after quantisation to one decimal place (decimetres),
// they serialise to clean JSON (e.g. "12.3" rather than a float's "12.300000190734863").
struct Observation {
    double crs = 0.0;
    double dst = 0.0;
};

}  // namespace radar::locator
