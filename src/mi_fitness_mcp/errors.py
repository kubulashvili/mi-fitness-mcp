class MiFitnessError(RuntimeError):
    pass


class AuthenticationError(MiFitnessError):
    pass


class RegionError(MiFitnessError):
    pass


class ProtocolError(MiFitnessError):
    pass
